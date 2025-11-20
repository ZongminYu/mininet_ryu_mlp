# improved_delay_controller.py
from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER
from ryu.controller.handler import set_ev_cls
from ryu.ofproto import ofproto_v1_3
from ryu.lib.packet import packet, ethernet, ipv4
from ipaddress import IPv4Address
import train

ACCESS_SWITCH_ID = 1
LOW_SWITCH_ID = 2
HIGH_SWITCH_ID = 3
CORE_SWITCH_ID = 4

PORT_MAP = {
    ACCESS_SWITCH_ID: {'host': 1, 'to_low': 2, 'to_high': 3},
    LOW_SWITCH_ID: {'from_access': 1, 'to_core': 2},
    HIGH_SWITCH_ID: {'from_access': 1, 'to_core': 2},
    CORE_SWITCH_ID: {'from_low': 1, 'from_high': 2, 'to_nat': 3},
}

IQIYI_IP = '39.156.66.10'
BAIDU_IP = '220.181.38.148'
GOOGLE_DNS_IP = '8.8.8.8'
HOST_IP = '10.0.0.1'
DEFAULT_PATH = 'low'

PATH_PREF = {
    IQIYI_IP: 'high',
    BAIDU_IP: 'low',
    GOOGLE_DNS_IP: 'high',
}

PATH_METRICS = {
    'low': {'delay': 100.0, 'bandwidth': 50.0},
    'high': {'delay': 5.0, 'bandwidth': 1000.0},
}

PATH_CONFIG = {
    'low': {
        'access_out': 'to_low',
        'middle_id': LOW_SWITCH_ID,
        'middle_from_access': 'from_access',
        'middle_to_core': 'to_core',
        'core_from_middle': 'from_low',
    },
    'high': {
        'access_out': 'to_high',
        'middle_id': HIGH_SWITCH_ID,
        'middle_from_access': 'from_access',
        'middle_to_core': 'to_core',
        'core_from_middle': 'from_high',
    },
}


def _is_multicast_ip(addr):
    try:
        return IPv4Address(addr).is_multicast
    except ValueError:
        return False


class ImprovedDelayController(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mac_to_port = {}
        self.datapaths = {}
        self.installed_qos_ips = set()
        self.qos_model = None
        self._load_qos_model()

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features_handler(self, ev):
        datapath = ev.msg.datapath
        parser = datapath.ofproto_parser
        ofproto = datapath.ofproto

        self.datapaths[datapath.id] = datapath

        match = parser.OFPMatch()
        actions = [parser.OFPActionOutput(ofproto.OFPP_CONTROLLER,
                                          ofproto.OFPCML_NO_BUFFER)]
        self.add_flow(datapath, 0, match, actions)
        self.install_base_flows(datapath)

    def add_flow(self, datapath, priority, match, actions, buffer_id=None):
        parser = datapath.ofproto_parser
        ofproto = datapath.ofproto
        inst = [parser.OFPInstructionActions(ofproto.OFPIT_APPLY_ACTIONS, actions)]
        if buffer_id:
            mod = parser.OFPFlowMod(datapath=datapath, buffer_id=buffer_id,
                                    priority=priority, match=match,
                                    instructions=inst)
        else:
            mod = parser.OFPFlowMod(datapath=datapath, priority=priority,
                                    match=match, instructions=inst)
        datapath.send_msg(mod)

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in_handler(self, ev):
        msg = ev.msg
        datapath = msg.datapath
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        in_port = msg.match['in_port']

        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocol(ethernet.ethernet)
        ipv4_pkt = pkt.get_protocol(ipv4.ipv4)

        if eth.ethertype == 0x88cc:  # Ignore LLDP
            return

        self.mac_to_port.setdefault(datapath.id, {})
        self.mac_to_port[datapath.id][eth.src] = in_port

        dst = eth.dst
        out_port = self.mac_to_port[datapath.id].get(dst, ofproto.OFPP_FLOOD)

        if ipv4_pkt:
            dest_ip = ipv4_pkt.dst
            if not _is_multicast_ip(dest_ip):
                path_type = self.choose_path_for_ip(dest_ip)
                if dest_ip not in self.installed_qos_ips:
                    if self.install_qos_path(dest_ip, path_type):
                        self.installed_qos_ips.add(dest_ip)

                out_port = self.resolve_qos_output(datapath.id, in_port, path_type)
                if out_port is None:
                    out_port = ofproto.OFPP_FLOOD

                actions = [parser.OFPActionOutput(out_port)]
                data = None if msg.buffer_id != ofproto.OFP_NO_BUFFER else msg.data
                out = parser.OFPPacketOut(datapath=datapath, buffer_id=msg.buffer_id,
                                          in_port=in_port, actions=actions,
                                          data=data)
                datapath.send_msg(out)
                return

        actions = [parser.OFPActionOutput(out_port)]
        match = parser.OFPMatch(in_port=in_port, eth_dst=dst)
        self.add_flow(datapath, 1, match, actions, msg.buffer_id)

        if msg.buffer_id == ofproto.OFP_NO_BUFFER:
            out = parser.OFPPacketOut(datapath=datapath, buffer_id=msg.buffer_id,
                                      in_port=in_port, actions=actions,
                                      data=msg.data)
            datapath.send_msg(out)

    def install_base_flows(self, datapath):
        parser = datapath.ofproto_parser
        ofproto = datapath.ofproto

        # Flood ARP locally so it不会触发 controller
        self.add_flow(
            datapath,
            20,
            parser.OFPMatch(eth_type=0x0806),
            [parser.OFPActionOutput(ofproto.OFPP_FLOOD)]
        )
        # 丢弃 IPv6
        self.add_flow(
            datapath,
            10,
            parser.OFPMatch(eth_type=0x86dd),
            []
        )
        # 丢弃 IPv4 多播 (01:00:5e:xx:xx:xx)
        self.add_flow(
            datapath,
            10,
            parser.OFPMatch(eth_dst=('01:00:5e:00:00:00', 'ff:ff:ff:00:00:00')),
            []
        )
        # 丢弃 IPv6 多播 (33:33:xx:xx:xx:xx)
        self.add_flow(
            datapath,
            10,
            parser.OFPMatch(eth_dst=('33:33:00:00:00:00', 'ff:ff:00:00:00:00')),
            []
        )
        # 丢弃除 ARP 之外的广播流量
        self.add_flow(
            datapath,
            9,
            parser.OFPMatch(eth_dst='ff:ff:ff:ff:ff:ff'),
            []
        )

    def install_qos_path(self, dest_ip, path_type):
        path_cfg = PATH_CONFIG[path_type]
        access_dp = self.datapaths.get(ACCESS_SWITCH_ID)
        middle_dp = self.datapaths.get(path_cfg['middle_id'])
        core_dp = self.datapaths.get(CORE_SWITCH_ID)
        if not access_dp or not middle_dp or not core_dp:
            self.logger.warning(
                "Datapath missing while installing %s path for %s (access=%s, middle=%s, core=%s)",
                path_type, dest_ip,
                bool(access_dp), bool(middle_dp), bool(core_dp)
            )
            return False

        access_parser = access_dp.ofproto_parser
        middle_parser = middle_dp.ofproto_parser
        core_parser = core_dp.ofproto_parser

        host_port = PORT_MAP[ACCESS_SWITCH_ID]['host']
        access_out = PORT_MAP[ACCESS_SWITCH_ID][path_cfg['access_out']]
        self.add_flow(
            access_dp,
            100,
            access_parser.OFPMatch(eth_type=0x0800, in_port=host_port, ipv4_dst=dest_ip),
            [access_parser.OFPActionOutput(access_out)]
        )
        self.add_flow(
            access_dp,
            100,
            access_parser.OFPMatch(eth_type=0x0800, in_port=access_out,
                                    ipv4_src=dest_ip, ipv4_dst=HOST_IP),
            [access_parser.OFPActionOutput(host_port)]
        )

        middle_in = PORT_MAP[path_cfg['middle_id']][path_cfg['middle_from_access']]
        middle_out = PORT_MAP[path_cfg['middle_id']][path_cfg['middle_to_core']]
        self.add_flow(
            middle_dp,
            100,
            middle_parser.OFPMatch(eth_type=0x0800, in_port=middle_in, ipv4_dst=dest_ip),
            [middle_parser.OFPActionOutput(middle_out)]
        )
        self.add_flow(
            middle_dp,
            100,
            middle_parser.OFPMatch(eth_type=0x0800, in_port=middle_out,
                                   ipv4_src=dest_ip, ipv4_dst=HOST_IP),
            [middle_parser.OFPActionOutput(middle_in)]
        )

        core_in = PORT_MAP[CORE_SWITCH_ID][path_cfg['core_from_middle']]
        nat_port = PORT_MAP[CORE_SWITCH_ID]['to_nat']
        self.add_flow(
            core_dp,
            100,
            core_parser.OFPMatch(eth_type=0x0800, in_port=core_in, ipv4_dst=dest_ip),
            [core_parser.OFPActionOutput(nat_port)]
        )
        self.add_flow(
            core_dp,
            100,
            core_parser.OFPMatch(eth_type=0x0800, in_port=nat_port,
                                 ipv4_src=dest_ip, ipv4_dst=HOST_IP),
            [core_parser.OFPActionOutput(core_in)]
        )
        self.logger.info("Installed %s path for %s", path_type, dest_ip)
        return True

    def _load_qos_model(self):
        try:
            self.qos_model = train.get_model()
            self.logger.info("QoS model loaded for path scoring")
        except Exception as exc:
            self.logger.error("Failed to load QoS model: %s", exc)
            self.qos_model = None

    def _score_path(self, path_name):
        metrics = PATH_METRICS.get(path_name)
        if not metrics or self.qos_model is None:
            return None
        return train.score_delay_bandwidth(metrics['delay'], metrics['bandwidth'], self.qos_model)

    def choose_path_for_ip(self, dest_ip):
        if dest_ip not in (IQIYI_IP, BAIDU_IP):
            return PATH_PREF.get(dest_ip, DEFAULT_PATH)

        if self.qos_model is None:
            return PATH_PREF.get(dest_ip, DEFAULT_PATH)

        scores = {}
        for path_name in PATH_METRICS.keys():
            score = self._score_path(path_name)
            if score is not None:
                scores[path_name] = score

        if not scores:
            return PATH_PREF.get(dest_ip, DEFAULT_PATH)

        if dest_ip == IQIYI_IP:
            selected = max(scores, key=scores.get)
        else:  # BAIDU_IP
            selected = min(scores, key=scores.get)

        self.logger.info("Model scores %s, chose %s for %s", scores, selected, dest_ip)
        return selected

    def resolve_qos_output(self, dpid, in_port, path_type):
        path_cfg = PATH_CONFIG[path_type]
        if dpid == ACCESS_SWITCH_ID:
            host_port = PORT_MAP[ACCESS_SWITCH_ID]['host']
            path_port = PORT_MAP[ACCESS_SWITCH_ID][path_cfg['access_out']]
            if in_port == host_port:
                return path_port
            if in_port == path_port:
                return host_port
        elif dpid == path_cfg['middle_id']:
            middle_in = PORT_MAP[dpid][path_cfg['middle_from_access']]
            middle_out = PORT_MAP[dpid][path_cfg['middle_to_core']]
            if in_port == middle_in:
                return middle_out
            if in_port == middle_out:
                return middle_in
        elif dpid == CORE_SWITCH_ID:
            nat_port = PORT_MAP[CORE_SWITCH_ID]['to_nat']
            spine_port = PORT_MAP[CORE_SWITCH_ID][path_cfg['core_from_middle']]
            if in_port == spine_port:
                return nat_port
            if in_port == nat_port:
                return spine_port
        return None