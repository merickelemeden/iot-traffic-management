from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER
from ryu.controller.handler import set_ev_cls
from ryu.ofproto import ofproto_v1_3
from ryu.lib.packet import packet, ethernet, ipv4, tcp, udp, arp, ether_types

class StatisticalQoS(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super(StatisticalQoS, self).__init__(*args, **kwargs)
        self.mac_to_port = {}
        
        # COMPETITOR SETTINGS
        self.STATS_WINDOW = 20  # Need 20 packets to decide
        self.flow_buffer = {}   # Stores packet sizes: { flow_key: [size1, size2...] }

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features_handler(self, ev):
        datapath = ev.msg.datapath
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        match = parser.OFPMatch()
        actions = [parser.OFPActionOutput(ofproto.OFPP_CONTROLLER, ofproto.OFPCML_NO_BUFFER)]
        self.add_flow(datapath, 0, match, actions)

    def add_flow(self, datapath, priority, match, actions, buffer_id=None):
        ofproto = datapath.ofproto
        parser = datapath.ofproto_parser
        inst = [parser.OFPInstructionActions(ofproto.OFPIT_APPLY_ACTIONS, actions)]
        if buffer_id:
            mod = parser.OFPFlowMod(datapath=datapath, buffer_id=buffer_id, priority=priority, match=match, instructions=inst)
        else:
            mod = parser.OFPFlowMod(datapath=datapath, priority=priority, match=match, instructions=inst)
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

        # --- STATISTICAL LOGIC ---
        ip_pkt = pkt.get_protocol(ipv4.ipv4)
        tcp_pkt = pkt.get_protocol(tcp.tcp)
        
        queue_id = 3 # Default to Bulk while waiting
        priority_level = 1
        install_rule = False # Only install if we have enough stats

        if ip_pkt:
            # Create Flow Key
            flow_key = (src, dst, ip_pkt.proto, 
                        tcp_pkt.src_port if tcp_pkt else 0, 
                        tcp_pkt.dst_port if tcp_pkt else 0)
            
            # 1. Add sample
            if flow_key not in self.flow_buffer:
                self.flow_buffer[flow_key] = []
            self.flow_buffer[flow_key].append(len(msg.data))
            
            # 2. Check Window Size
            samples = self.flow_buffer[flow_key]
            
            if len(samples) < self.STATS_WINDOW:
                # NOT READY: Do NOT install flow rule yet.
                # Just forward this packet to Default Queue (3)
                self.logger.info(f"COMPETITOR: Gathering samples... ({len(samples)}/{self.STATS_WINDOW})")
                install_rule = False 
            else:
                # READY: Calculate Average
                avg_size = sum(samples) / len(samples)
                self.logger.info(f"COMPETITOR: Stats Ready! Avg Size: {avg_size}")
                
                if ip_pkt.proto == 17 and avg_size > 900:
                    queue_id = 0 # Video
                    priority_level = 10
                elif avg_size < 200:
                    queue_id = 2 # Sensor
                    priority_level = 5
                
                install_rule = True # Now we can allow the flow table update

        # --- ACTION ---
        actions = [parser.OFPActionSetQueue(queue_id), parser.OFPActionOutput(out_port)]

        if out_port != ofproto.OFPP_FLOOD and install_rule:
            # Only install if we are done calculating
            match_kwargs = {'in_port': in_port, 'eth_dst': dst, 'eth_src': src, 'eth_type': ether_types.ETH_TYPE_IP}
            if ip_pkt: match_kwargs['ip_proto'] = ip_pkt.proto
            
            match = parser.OFPMatch(**match_kwargs)
            if msg.buffer_id != ofproto.OFP_NO_BUFFER:
                self.add_flow(datapath, priority_level, match, actions, msg.buffer_id)
                return
            else:
                self.add_flow(datapath, priority_level, match, actions)

        data = None
        if msg.buffer_id == ofproto.OFP_NO_BUFFER:
            data = msg.data

        out = parser.OFPPacketOut(datapath=datapath, buffer_id=msg.buffer_id,
                                  in_port=in_port, actions=actions, data=data)
        datapath.send_msg(out)