#!/bin/bash
pkill -f controller
pkill -f ovs
mn -c
service openvswitch-switch start
