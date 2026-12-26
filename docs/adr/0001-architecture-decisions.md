# ADR-0001: CareOps Core Architecture Decisions

- **Status:** Accepted
- **Date:** 2026-12-26
- **Scope:** CareOps MVP through Milestone 6 (₹0 local runtime baseline)

## Decisions

### 1. Eclipse Mosquitto 2.x instead of Kafka / Redpanda
- **Decision:** Use Mosquitto 2.x (MQTT 5.0, QoS 1, topic ACLs, retained LWT).
- **Rationale:** Hospital MEP telemetry in this twin is ~8–40 msg/s. Mosquitto uses ~4–25 MB RAM, provides native IoT keepalive & Last Will and Testament (`OFFLINE`) for rover disconnect detection, and eliminates JVM/broker cluster overhead.

### 2. Plain PostgreSQL 17 instead of TimescaleDB
- **Decision:** Use native `PARTITION BY RANGE (recorded_at)` with composite PK `(sensor_id, recorded_at)` and `BRIN(recorded_at)`.
- **Rationale:** Avoids non-OSI TSL licensing, keeps ACID state machine + JSONB + `SKIP LOCKED` outbox + `careops_ai_ro` read-only role in one engine, and handles <100M rows/month cleanly.

### 3. Bounded 4-Node LangGraph + Deterministic Rule-Tree Fallback instead of Open-Loop Agents
- **Decision:** AI reasoning runs strictly read-only (`careops_ai_ro`) inside a 4-node graph with deterministic schema/ID-allowlist/safety/numeric validation and max 2 retries before falling back to a rule tree.
- **Rationale:** Prevents hallucinated evidence IDs, unauthorized actuation, and cloud-outage stalls. The entire platform runs identically with `AI_MODE=OFF`.

### 4. ROS 2 Jazzy + `LOOPBACK_2D` Grid A* Baseline instead of Gazebo Classic
- **Decision:** Default to `ROBOT_SIM_MODE=LOOPBACK_2D` in `ros:jazzy-ros-base` (`~120 MiB` RSS) with optional Gazebo Harmonic SDF worlds for >=16 GB RAM hosts.
- **Rationale:** Gazebo Classic is EOL; Gazebo 3D crashes frequently under WSLg D3D12 / 8 GB laptops. `LOOPBACK_2D` runs headless in CI and tests real geofence, velocity cap (`0.5 m/s`), `/e_stop`, battery `< 20%`, replanning, and blocked-corridor aborts deterministically.

### 5. Traefik Ingress instead of Ingress NGINX
- **Decision:** Configure Helm chart with `ingressClassName: traefik` and strict `NetworkPolicy` isolation.
- **Rationale:** Traefik is built into `k3s` at ₹0 overhead and avoids deprecated Ingress NGINX maintenance risk.

