#!/bin/bash
sudo ovs-ofctl -O OpenFlow13 dump-flows s2 | grep 220.181.38.148

sudo ovs-ofctl -O OpenFlow13 dump-flows s3 | grep 39.156.66.10
