#!/usr/bin/python

from mininet.net import Mininet
from mininet.node import RemoteController, OVSKernelSwitch
from mininet.cli import CLI
from mininet.log import setLogLevel, info
import os
import time

def qos_topology():
    net = Mininet(controller=RemoteController, switch=OVSKernelSwitch)

    info('*** Adding Controller\n')
    c0 = net.addController('c0', controller=RemoteController, ip='127.0.0.1', port=6633)

    info('*** Adding Switch\n')
    s1 = net.addSwitch('s1', protocols="OpenFlow13")

    info('*** Adding Hosts\n')
    h1 = net.addHost('h1', ip='10.0.0.1', mac='00:00:00:00:00:01') # Video
    h2 = net.addHost('h2', ip='10.0.0.2', mac='00:00:00:00:00:02') # Sensor
    h3 = net.addHost('h3', ip='10.0.0.3', mac='00:00:00:00:00:03') # Bulk
    h4 = net.addHost('h4', ip='10.0.0.4', mac='00:00:00:00:00:04') # Receiver

    info('*** Creating Links\n')
    net.addLink(h1, s1)
    net.addLink(h2, s1)
    net.addLink(h3, s1)
    net.addLink(h4, s1)

    info('*** Starting Network\n')
    net.start()

    # --- QoS CONFIGURATION (Work-Conserving) ---
    info('*** Configuring OVS QoS on s1-eth4\n')
    os.system('ovs-vsctl -- destroy QoS s1-eth4 -- clear Port s1-eth4 qos')
    
    # Queue 0: Video (5Mbps Guaranteed)
    # Queue 1: MQTT (2Mbps Guaranteed)
    # Queue 2: Sensor (Strict Priority / Low Latency)
    # Queue 3: Bulk (1Mbps Min / 10Mbps Max - Work Conserving)
    cmd = "ovs-vsctl -- set Port s1-eth4 qos=@newqos -- " \
          "--id=@newqos create QoS type=linux-htb other-config:max-rate=10000000 queues=0=@q0,1=@q1,2=@q2,3=@q3 -- " \
          "--id=@q0 create Queue other-config:min-rate=5000000 other-config:max-rate=10000000 -- " \
          "--id=@q1 create Queue other-config:min-rate=2000000 other-config:max-rate=10000000 -- " \
          "--id=@q2 create Queue other-config:min-rate=500000 other-config:max-rate=2000000 -- " \
          "--id=@q3 create Queue other-config:min-rate=1000000 other-config:max-rate=10000000"
    
    os.system(cmd)
    info('*** QoS Configuration Applied.\n')

    # --- AUTOMATED EXPERIMENT COMMANDS (LONG DURATION) ---
    info('*** Launching xterms and auto-starting traffic...\n')
    
    # 1. Receiver (h4): Listens for 140 seconds total
    # Saves logs to files automatically
    h4.cmd('xterm -T "h4: RECEIVER" -n "h4" -e "iperf -s -u -i 1 > h4_udp_video.txt & iperf -s -i 1 > h4_tcp_bulk.txt & tail -f h4_tcp_bulk.txt" &')
    
    time.sleep(2) 

    # 2. Bulk (h3): Starts at 2s, runs for 120s.
    # This provides the long-term saturation baseline.
    h3.cmd('xterm -T "h3: BULK (Background)" -n "h3" -e "echo Starting BULK LONG RUN...; sleep 2; iperf -c 10.0.0.4 -t 120; bash" &')

    # 3. Video (h1): Starts at 30s, runs for 60s.
    # This tests stability over a full minute.
    h1.cmd('xterm -T "h1: VIDEO (Priority)" -n "h1" -e "echo Waiting 30s to start video...; sleep 30; echo STARTING VIDEO; iperf -c 10.0.0.4 -u -b 5M -l 1200 -t 60; echo VIDEO ENDED; bash" &')

    # 4. Sensor (h2): Starts at 40s (Deep in congestion), sends 50 pings.
    # 50 samples give us a much better "Average Latency" for the report.
    h2.cmd('xterm -T "h2: SENSOR (Latency)" -n "h2" -e "echo Waiting 40s for congestion...; sleep 40; echo PINGING 50x...; ping -c 50 10.0.0.4 > h2_ping_log.txt; tail -f h2_ping_log.txt" &')
    
    info('*** Experiment Running... Wait 140 seconds for completion.\n')
    
    CLI(net)
    net.stop()

if __name__ == '__main__':
    setLogLevel('info')
    qos_topology()
