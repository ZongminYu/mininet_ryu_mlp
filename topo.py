#!/usr/bin/env python3
from mininet.net import Mininet
from mininet.node import OVSKernelSwitch, RemoteController
from mininet.cli import CLI
from mininet.log import setLogLevel, info
import os
import subprocess

def get_default_interface():
    """获取系统的默认网络接口"""
    try:
        # 尝试多种方法获取默认接口
        result = subprocess.check_output("ip route | grep default | awk '{print $5}' | head -1", 
                                       shell=True, text=True).strip()
        if result:
            return result
    except:
        pass
    
    # 如果上述方法失败，使用eth0作为默认
    return 'eth0'

def networkWithInternet():
    # 创建网络
    net = Mininet(
        switch=OVSKernelSwitch,
        controller=None,
        autoSetMacs=True,
        autoStaticArp=True,
        ipBase='10.0.0.0/24'
    )
    net.addController('ryu', controller=RemoteController, ip='127.0.0.1', port=6653)

    # 创建主机和交换机
    h1 = net.addHost('h1', ip='10.0.0.1/24', defaultRoute='via 10.0.0.254')
    s1 = net.addSwitch('s1', failMode='secure', protocols='OpenFlow13')  # 接入
    s2 = net.addSwitch('s2', failMode='secure', protocols='OpenFlow13')  # 低速支路
    s3 = net.addSwitch('s3', failMode='secure', protocols='OpenFlow13')  # 高速支路
    s4 = net.addSwitch('s4', failMode='secure', protocols='OpenFlow13')  # 汇聚/NAT
    
    # 创建NAT网关节点
    nat = net.addNAT('nat', ip='10.0.0.254/24', connect=False)

    # 网络拓扑连接
    # h1----s1----s2
    #       |      |
    #       s3----s4----nat
    net.addLink(h1, s1)
    net.addLink(s1, s2)   
    net.addLink(s1, s3)  
    net.addLink(s2, s4)
    net.addLink(s3, s4)
    net.addLink(nat, s4)

    net.start()
    
    # 手动配置NAT
    default_interface = get_default_interface()
    print(f"Using external interface: {default_interface}")
    
    # 配置NAT节点
    nat.cmd('sysctl -w net.ipv4.ip_forward=1')
    
    # 设置NAT规则
    nat.cmd(f'iptables -t nat -A POSTROUTING -o {default_interface} -j MASQUERADE')
    nat.cmd(f'iptables -A FORWARD -i nat-eth0 -o {default_interface} -j ACCEPT')
    nat.cmd(f'iptables -A FORWARD -i {default_interface} -o nat-eth0 -m state --state RELATED,ESTABLISHED -j ACCEPT')

    h1.cmd('echo "nameserver 8.8.8.8" > /etc/resolv.conf')
    nat.cmd('echo "nameserver 8.8.8.8" > /etc/resolv.conf')
    
    print(f'******test******')
    print(f'h1---->IQIYI_IP')
    h1.cmd('ping -c 3 39.156.66.10')
    print(f'h1---->BAIDU_IP')
    h1.cmd('ping -c 5 220.181.38.148')


    CLI(net)
    net.stop()

if __name__ == '__main__':
    setLogLevel('info')
    networkWithInternet()
