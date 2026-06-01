from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER
from ryu.controller.handler import set_ev_cls
from ryu.ofproto import ofproto_v1_3
from ryu.lib.packet import packet, ethernet, ipv4, tcp, udp, arp, ether_types

class HeuristicQoS(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super(HeuristicQoS, self).__init__(*args, **kwargs)
        self.mac_to_port = {}
        # Keep track of flows we have already logged to prevent spam
        self.logged_flows = set()

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features_handler(self, ev):
        datapath = ev.msg.datapath
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        match = parser.OFPMatch()
        actions = [parser.OFPActionOutput(ofproto.OFPP_CONTROLLER,
                                          ofproto.OFPCML_NO_BUFFER)]
        self.add_flow(datapath, 0, match, actions)

    def add_flow(self, datapath, priority, match, actions, buffer_id=None):
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        inst = [parser.OFPInstructionActions(ofproto.OFPIT_APPLY_ACTIONS, actions)]
        
        # KEY FIX: Always send the FlowMod. 
        # If buffer_id is valid, we also tell the switch to process that buffered packet.
        if buffer_id:
            mod = parser.OFPFlowMod(datapath=datapath, buffer_id=buffer_id,
                                    priority=priority, match=match,
                                    instructions=inst)
        else:
            mod = parser.OFPFlowMod(datapath=datapath, priority=priority,
                                    match=match, instructions=inst)
        datapath.send_msg(mod)

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def _packet_in_handler(self, ev):
        msg = ev.msg
        datapath = msg.datapath
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        in_port = msg.match['in_port']

        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocols(ethernet.ethernet)[0]

        if eth.ethertype == ether_types.ETH_TYPE_LLDP: return
        if eth.ethertype == ether_types.ETH_TYPE_IPV6: return

        dst = eth.dst
        src = eth.src
        dpid = datapath.id

        self.mac_to_port.setdefault(dpid, {})
        self.mac_to_port[dpid][src] = in_port

        out_port = ofproto.OFPP_FLOOD
        if dst in self.mac_to_port[dpid]:
            out_port = self.mac_to_port[dpid][dst]

        # --- CLASSIFICATION ---
        queue_id = 3 # Default: Bulk
        priority_level = 1
        
        ip_pkt = pkt.get_protocol(ipv4.ipv4)
        tcp_pkt = pkt.get_protocol(tcp.tcp)
        
        # Match Arguments: Start with basic L2/Port
        match_kwargs = {'in_port': in_port, 'eth_dst': dst, 'eth_src': src}

        log_msg = None
        flow_signature = None

        if pkt.get_protocol(arp.arp):
            queue_id = 2 
            match_kwargs['eth_type'] = ether_types.ETH_TYPE_ARP
            
        elif ip_pkt:
            proto = ip_pkt.proto
            pkt_len = len(msg.data)
            
            match_kwargs['eth_type'] = ether_types.ETH_TYPE_IP
            match_kwargs['ip_proto'] = proto
            match_kwargs['ipv4_src'] = ip_pkt.src
            match_kwargs['ipv4_dst'] = ip_pkt.dst

            # Generate a signature to limit logs (SrcIP, DstIP, Proto)
            flow_signature = (ip_pkt.src, ip_pkt.dst, proto)

            # Rule 1: Video (UDP > 1000)
            if proto == 17 and pkt_len > 1000:
                queue_id = 0
                priority_level = 10
                log_msg = "OURS: Video Detected -> Queue 0"

            # Rule 2: MQTT (TCP 1883)
            elif proto == 6 and tcp_pkt and (tcp_pkt.src_port == 1883 or tcp_pkt.dst_port == 1883):
                queue_id = 1
                priority_level = 8
                # Add TCP ports to match so we don't capture other TCP traffic
                match_kwargs['tcp_src'] = tcp_pkt.src_port
                match_kwargs['tcp_dst'] = tcp_pkt.dst_port
                log_msg = "OURS: MQTT Detected -> Queue 1"

            # Rule 3: ICMP/Ping (Explicit)
            elif proto == 1:
                queue_id = 2
                priority_level = 10
                log_msg = "OURS: ICMP/Ping Detected -> Queue 2"

            # Rule 4: Sensor/Small (Fallback)
            # CRITICAL FIX: Ignore TCP (Proto 6) here to avoid capturing Bulk ACKs
            elif pkt_len < 200 and proto != 6:
                queue_id = 2
                priority_level = 5
                log_msg = "OURS: Small UDP/Other Detected -> Queue 2"

        # --- LOGGING (Prevent Spam) ---
        if log_msg and flow_signature and flow_signature not in self.logged_flows:
            self.logger.info(log_msg)
            self.logged_flows.add(flow_signature)

        # --- INSTALL FLOW ---
        actions = [parser.OFPActionSetQueue(queue_id), parser.OFPActionOutput(out_port)]

        if out_port != ofproto.OFPP_FLOOD:
            match = parser.OFPMatch(**match_kwargs)
            # Verify if we have a buffer_id to finish the handshake
            if msg.buffer_id != ofproto.OFP_NO_BUFFER:
                self.add_flow(datapath, priority_level, match, actions, msg.buffer_id)
            else:
                self.add_flow(datapath, priority_level, match, actions)

        # Send the specific packet out immediately (PacketOut)
        data = None
        if msg.buffer_id == ofproto.OFP_NO_BUFFER:
            data = msg.data

        out = parser.OFPPacketOut(datapath=datapath, buffer_id=msg.buffer_id,
                                  in_port=in_port, actions=actions, data=data)
        datapath.send_msg(out)
