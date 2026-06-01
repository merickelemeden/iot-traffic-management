# IoT Traffic Management with SDN and Heuristic QoS

A comparative evaluation of two SDN-based QoS controllers for IoT network traffic, built with **Ryu** and **Mininet**. The project benchmarks a heuristic per-packet classifier against a statistical (windowed) baseline under realistic congestion scenarios.

## Architecture

```
  h1 (Video)   h2 (Sensor/Ping)   h3 (Bulk)
       \               |               /
        +-------------s1--------------+
                       |
                      h4 (Receiver)
                       |
                  Ryu Controller
```

A single OVS switch (`s1`) is managed by a remote Ryu controller. QoS is enforced on the egress port toward the receiver (`s1-eth4`) using Linux HTB queues.

## Queue Configuration

| Queue | Traffic Type | Min Rate | Max Rate |
|---|---|---|---|
| Q0 | Video (UDP > 1,000 B) | 5 Mbps | 10 Mbps |
| Q1 | MQTT (TCP port 1883) | 2 Mbps | 10 Mbps |
| Q2 | Sensor / ICMP (small or explicit) | 0.5 Mbps | 2 Mbps |
| Q3 | Bulk (everything else) | 1 Mbps | 10 Mbps |

## Controllers

### Heuristic (`controllers/qos_controller_heuristic.py`)
Classifies each new flow **immediately** on the first packet using explicit rules:

1. **Video** — UDP + packet size > 1,000 B → Q0
2. **MQTT** — TCP port 1883 → Q1
3. **ICMP/Ping** — explicit match → Q2
4. **Sensor** — non-TCP packet size < 200 B → Q2
5. **Bulk** — default → Q3

Flow rules are installed instantly, so all subsequent packets are handled in the dataplane without controller involvement.

### Statistical (`controllers/qos_controller_statistical.py`)
Accumulates a **20-packet window** per flow before classifying. During the observation window every packet is forwarded via the default bulk queue. Classification uses the average packet size over the window.

## Experiment Design

The topology script (`qos_topology.py`) runs a fixed congestion scenario over 120 seconds:

| Time | Host | Action |
|---|---|---|
| t=0s | h3 | TCP bulk flow starts (120 s) — baseline saturation |
| t=30s | h1 | UDP video flow starts (60 s, 5 Mbps, 1,200 B packets) |
| t=40s | h2 | ICMP ping × 50 — sensor latency measurement under congestion |

Each controller was run 3 times and results saved to the `results/` directory.

## Files

```
controllers/
  qos_controller_heuristic.py     # Heuristic Ryu controller
  qos_controller_statistical.py   # Statistical (windowed) Ryu controller

results/
  heuristic/
    heuristic_video_{1,2,3}.txt   # Video throughput — heuristic controller
    heuristic_bulk_{1,2,3}.txt    # Bulk throughput — heuristic controller
    heuristic_ping_{1,2,3}.txt    # Sensor ping latency — heuristic controller
  statistical/
    statistical_video_{1,2,3}.txt # Video throughput — statistical controller
    statistical_bulk_{1,2,3}.txt  # Bulk throughput — statistical controller
    statistical_ping_{1,2,3}.txt  # Sensor ping latency — statistical controller

qos_topology.py                   # Mininet topology + automated experiment
report.pdf                        # Full project report (design, results, analysis)
```

## Requirements

- Python 3
- [Ryu SDN Framework](https://ryu-sdn.org/) — `pip install ryu`
- [Mininet](http://mininet.org/)
- Open vSwitch (OVS)
- Linux (Ubuntu 20.04 recommended)

## Running the Experiment

**1. Start one of the Ryu controllers:**
```bash
# Heuristic controller
ryu-manager controllers/qos_controller_heuristic.py

# Or the statistical controller
ryu-manager controllers/qos_controller_statistical.py
```

**2. In a separate terminal, start the Mininet topology (requires root):**
```bash
sudo python3 qos_topology.py
```

The script configures HTB QoS queues on `s1-eth4`, launches xterm windows for each host, and starts the automated traffic sequence. Results are saved to `h4_udp_video.txt`, `h4_tcp_bulk.txt`, and `h2_ping_log.txt` on the Mininet hosts.
