
# Intelligent Multi-Agent Urban Traffic Management

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![SUMO](https://img.shields.io/badge/Eclipse_SUMO-1.28-orange)
![Scikit-learn](https://img.shields.io/badge/Scikit--learn-Machine_Learning-F7931E?logo=scikitlearn&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-Reinforcement_Learning-EE4C2C?logo=pytorch&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-Web_Interface-black?logo=flask)
![CRISP-DM](https://img.shields.io/badge/Methodology-CRISP--DM-blue)

An intelligent urban traffic management system combining **machine learning, multi-agent systems, cooperative decision-making, and reinforcement learning** to optimize traffic signal control in a simulated urban environment.

Built on top of Eclipse SUMO, the system integrates short-term traffic forecasting, decentralized intersection agents, emergency vehicle prioritization, pedestrian-aware control, and an interactive simulation interface.

---

## Project Highlights

| Achievement | Result |
|---|---:|
| Raw traffic observations | 134,400 |
| Supervised learning samples | 129,600 |
| Dataset generation simulations | 20 |
| Traffic demand scenarios | 4 |
| Autonomous intersection agents | 4 |
| Forecasting horizon | 30 seconds |
| Forecasting input features | 42 |
| Queue prediction MAE | 0.8902 vehicles |
| MAE reduction vs. persistence baseline | 46.5% |
| MAE reduction vs. cycle-lag baseline | 31.8% |
| Demonstration launcher self-tests | 11/11 passed |

---

## Interactive Simulation

The project includes a local web interface for launching and comparing traffic management strategies in real time.

The interface supports:

- Rush-hour congestion management
- Emergency vehicle prioritization
- Pedestrian-aware traffic control
- Cooperative intersection agents
- Reinforcement learning agents
- Side-by-side baseline and intelligent controller comparisons

### Rush-Hour Traffic Management

| Fixed-Time Controller | Cooperative Multi-Agent Controller |
|---|---|
| ![Fixed controller](results/ut05/launcher/screenshots/card1_side_baseline_fixed/t01230.png) | ![Cooperative controller](results/ut05/launcher/screenshots/card1_side_agent_cooperative/t01230.png) |

### Emergency Vehicle Prioritization

![Emergency vehicle prioritization](results/ut05/launcher/screenshots/card3_agent_agent_priority/t00610.png)

### Pedestrian-Aware Control

![Pedestrian-aware traffic management](results/ut05/launcher/screenshots/card4_agent_agent_ped_coop/t00330.png)

### Reinforcement Learning

![Reinforcement learning agent](results/ut05/launcher/screenshots/card6_agent_agent_rl/t00610.png)

---

## 1. Project Overview

Traditional fixed-time traffic lights operate according to predefined schedules, regardless of changing traffic conditions.

This project explores an alternative approach in which autonomous intersection agents observe local traffic conditions, anticipate future congestion, communicate with neighboring intersections, and dynamically adapt signal timing.

The main objectives are to:

- Anticipate congestion through short-term queue forecasting.
- Improve traffic flow through adaptive signal control.
- Coordinate decisions between neighboring intersections.
- Reduce waiting times and unnecessary stops.
- Prioritize emergency vehicles.
- Account for pedestrian waiting times and crossing safety.
- Investigate reinforcement learning as an alternative to deterministic control policies.
- Evaluate controller performance under different traffic demand conditions.

The system was developed incrementally across five interconnected work packages.

---

## 2. System Architecture

```mermaid
flowchart TD
    SUMO["Eclipse SUMO<br/>Urban Traffic Environment"]
    TRACI["TraCI<br/>Real-Time Traffic Observations"]
    DATA["Traffic Data Pipeline<br/>Collection and Feature Engineering"]
    ML["Queue Forecasting<br/>Histogram Gradient Boosting"]
    COORD["Simulation Coordinator"]
    AGENTS["Four Intersection Agents"]
    COMM["Inter-Agent Communication<br/>Congestion and Spillback Information"]
    POLICY["Decision Policies<br/>Reactive / Predictive / Cooperative / RL"]
    SAFETY["Safety Supervisor"]
    CONTROL["Traffic Signal Control"]
    METRICS["Experiment Logging and Evaluation"]
    GUI["Interactive Web Launcher"]

    SUMO --> TRACI
    TRACI --> DATA
    DATA --> ML
    TRACI --> COORD
    COORD --> AGENTS
    ML --> AGENTS
    AGENTS <--> COMM
    AGENTS --> POLICY
    POLICY --> SAFETY
    SAFETY --> CONTROL
    CONTROL --> SUMO
    COORD --> METRICS
    GUI --> COORD
```

The architecture separates traffic perception, forecasting, agent decision-making, safety supervision, and simulation execution into dedicated components.

A central simulation coordinator manages the TraCI connection, while individual intersection agents maintain their own local observations and decision logic.

---

## 3. Development Pipeline

| Phase | Component | Description |
|---|---|---|
| UT-01 | Simulation Environment | Urban road network, traffic demand generation, fixed-time signals and baseline evaluation |
| UT-02 | Data Engineering | Automated traffic observation, data validation, feature engineering and dataset construction |
| UT-03 | Machine Learning | Short-term queue forecasting, model selection, benchmarking and inference packaging |
| UT-04 | Multi-Agent Systems | Autonomous intersection agents, predictive control, communication and safety supervision |
| UT-05 | Extended Scenarios | Emergency vehicles, pedestrians, reinforcement learning and interactive demonstration |

---

## 4. Urban Traffic Simulation — UT-01

The simulation environment was developed using [Eclipse SUMO](https://eclipse.dev/sumo/), an open-source microscopic traffic simulator.

### Network Topology

```text
        N1                 N2
        |                  |
 W1 --- J1 -------------- J2 --- E1
        |                  |
 W2 --- J3 -------------- J4 --- E2
        |                  |
        S1                 S2
```

The network includes:

- Four signalized intersections arranged in a 2×2 urban grid.
- Eight external boundary nodes.
- Twelve bidirectional roads.
- Twenty-four directed traffic lanes.
- Forty-eight controlled turning movements.
- A speed limit of 50 km/h.
- Configurable and seed-controlled vehicle demand.

### Traffic Demand Scenarios

| Scenario | Description |
|---|---|
| Low | Light traffic conditions |
| Medium | Moderate traffic demand |
| High | Heavy traffic and congestion |
| Asymmetric | Uneven traffic distribution across the network |

A fixed-time signal controller provides the reference baseline for evaluating adaptive control strategies.

---

## 5. Data Engineering — UT-02

A dedicated data pipeline collects traffic observations directly from SUMO through the TraCI interface.

### Collected Information

- Vehicle counts
- Stopped vehicle counts
- Mean vehicle speeds
- Vehicle arrivals
- Traffic light states
- Signal phase durations
- Collision and teleport indicators

### Dataset Construction

The dataset was generated from 20 simulation runs covering four demand scenarios and five random seeds.

| Dataset Property | Value |
|---|---:|
| Simulation runs | 20 |
| Raw observations | 134,400 |
| Supervised samples | 129,600 |
| Incoming intersection lanes | 16 |
| Sampling interval | 10 seconds |
| Forecasting horizon | 30 seconds |

### Data Processing

The pipeline includes:

- Automated TraCI data collection.
- Temporal alignment of traffic observations.
- Sliding-window feature generation.
- Future queue-length target construction.
- Data quality checks and incident annotation.
- Dataset validation and reproducibility manifests.
- Run-level training, validation and test separation.

### Dataset Splitting

| Split | Independent Runs | Samples Before Quality Filtering |
|---|---:|---:|
| Training | 12 | 77,760 |
| Validation | 4 | 25,920 |
| Testing | 4 | 25,920 |

The dataset is split by simulation run rather than randomly splitting individual observations, reducing the risk of temporal leakage between training and evaluation datasets.

---

## 6. Traffic Forecasting — UT-03

The forecasting component predicts the number of stopped vehicles on each incoming lane 30 seconds into the future.

The machine learning workflow follows the CRISP-DM methodology, including data understanding, preparation, modeling and evaluation.

### Feature Engineering

Each prediction uses a 42-dimensional feature vector composed of:

| Feature Group | Number of Features |
|---|---:|
| Historical queue lengths | 13 |
| Historical vehicle counts | 13 |
| Historical mean speeds | 13 |
| Recent vehicle arrivals | 1 |
| Current signal state | 1 |
| Elapsed signal state duration | 1 |
| **Total** | **42** |

Historical observations are collected at 10-second intervals.

### Evaluated Models

- Persistence baseline
- Signal cycle-lag baseline
- Random Forest Regressor
- Histogram Gradient Boosting Regressor

### Forecasting Results

The selected model was evaluated on 25,920 held-out samples covering all four traffic demand scenarios.

| Model | MAE | RMSE |
|---|---:|---:|
| Persistence | 1.6632 | 3.6478 |
| Cycle Lag | 1.3054 | 3.2200 |
| Random Forest | 0.9059 | 2.2741 |
| **Histogram Gradient Boosting** | **0.8902** | **2.1692** |

The selected Histogram Gradient Boosting model achieved:

- **46.5% lower MAE** compared with the persistence baseline.
- **31.8% lower MAE** compared with the cycle-lag baseline.

### Performance by Traffic Scenario

| Scenario | HGB MAE | Persistence MAE | Cycle-Lag MAE |
|---|---:|---:|---:|
| Low | 0.1112 | 0.2213 | 0.1809 |
| Medium | 0.3140 | 0.7605 | 0.5261 |
| High | 2.7825 | 4.8525 | 3.9273 |
| Asymmetric | 0.3529 | 0.8184 | 0.5873 |

### Model Integration

The selected forecasting model is packaged for integration with the multi-agent control system.

The inference interface includes:

- Serialized model artifacts using Joblib.
- Input feature schema validation.
- Model and feature integrity checks.
- Real-time feature buffering.
- Forecast validity monitoring.
- Handling of incomplete and unsupported observations.
- Nonnegative queue predictions.

The recorded warm inference benchmark for a four-lane batch achieved a median inference latency of approximately **16 ms** on the development machine.

Detailed evaluation: [UT-03 Final Test Report](docs/ut03_final_test_report.md).

---

## 7. Intelligent Multi-Agent System — UT-04

Each intersection is represented by an autonomous software agent responsible for observing traffic conditions and requesting signal control actions.

### Agent Architecture

```mermaid
flowchart LR
    OBS["Local Traffic Observations"] --> STATE["Internal Agent State"]
    STATE --> FORECAST["Queue Forecasting"]
    STATE --> DECISION["Decision Policy"]
    FORECAST --> DECISION
    NEIGHBORS["Neighboring Agents"] --> MESSAGES["Communication Broker"]
    MESSAGES --> DECISION
    DECISION --> ACTION["Requested Action"]
    ACTION --> SUPERVISOR["Safety Supervisor"]
    SUPERVISOR --> SIGNAL["Traffic Signal"]
```

Each agent integrates:

- Local traffic perception.
- Historical observation buffers.
- Machine learning-based queue predictions.
- Traffic signal state tracking.
- Inter-agent communication.
- Decision policies.
- Safety-constrained action execution.

### Control Strategies

| Strategy | Decision Mechanism |
|---|---|
| Fixed | Predefined traffic signal timing |
| Reactive | Decisions based on current traffic observations |
| Predictive | Decisions combining observations and queue forecasts |
| Predictive Raw | Forecast-based ablation without the standard observed-queue floor |
| Cooperative | Predictive control combined with neighboring intersection information |

### Inter-Agent Communication

Neighboring intersection agents exchange information about traffic pressure and downstream congestion.

The cooperative policy incorporates:

- Downstream congestion awareness.
- Potential queue spillback.
- Upstream vehicle release pressure.
- Short-term traffic forecasts.
- Local traffic demand.

The objective is to move beyond isolated intersection optimization toward coordinated network-level traffic management.

### Safety Supervision

Agent requests are reviewed by an independent safety supervisor before being applied to the simulation.

The supervisor enforces configured constraints relating to:

- Minimum and maximum green duration.
- Valid phase transitions.
- Yellow and all-red clearance phases.
- Supported decision intervals.
- Incident handling.
- Signal command verification.

These mechanisms constrain agent actions but do not constitute a formal road-safety certification.

### Experimental Evaluation

Control strategies are compared using matched simulation scenarios and random seeds.

Evaluation metrics include:

- Vehicle waiting time.
- Travel time and time loss.
- Traffic throughput.
- Queue lengths.
- Collision and teleport events.
- Signal switching behavior.
- Forecast availability.
- Safety supervisor interventions.

![Multi-agent controller comparison](results/ut04/experiments/full/comparison.png)

Detailed architecture: [System Architecture Brief](docs/ut05/ARCHITECTURE_BRIEF.md).

---

## 8. Extended Traffic Scenarios — UT-05

The original multi-agent system was extended to address more complex traffic management requirements.

### 8.1 Emergency Vehicle Prioritization

The system incorporates emergency vehicle detection and priority-aware traffic signal control.

Agents can consider:

- Emergency vehicle location.
- Estimated arrival time.
- Current signal state.
- Vehicle approach direction.
- Information exchanged between neighboring intersections.

Emergency-specific policies allow controlled signal adaptations, subject to supervisor constraints.

The experiments compare cooperative control with emergency-priority strategies under different traffic conditions.

### 8.2 Pedestrian-Aware Traffic Management

The simulation network was extended with sidewalks and pedestrian crossings.

The pedestrian-aware controller incorporates:

- Pedestrian waiting demand.
- Crossing occupancy.
- Pedestrian waiting duration.
- Vehicle congestion.
- Minimum crossing service constraints.

A pedestrian-specific supervisor can veto conflicting traffic signal requests.

A parameter sweep explores the trade-off between pedestrian service and vehicle traffic performance.

![Pedestrian control trade-off](results/ut05/peds/sweep/tradeoff.png)

### 8.3 Multi-Agent Reinforcement Learning

A reinforcement learning component explores whether intersection agents can learn traffic signal control strategies through interaction with the simulation environment.

The reinforcement learning approach uses a shared-parameter Deep Q-Network (DQN) across the four intersection agents.

The design includes:

- Deep Q-Learning with PyTorch.
- Double DQN.
- Experience replay.
- Target network updates.
- Epsilon-greedy exploration.
- Separate training, validation and evaluation seeds.
- Safety-constrained action execution.
- Forecast and communication ablation experiments.

#### Agent Observations

The RL agent incorporates information about:

- Local vehicle counts and queue lengths.
- Predicted queue lengths.
- Forecast validity.
- Neighboring intersection messages.
- Signal states and timing.
- Emergency vehicles.
- Pedestrian demand and crossing occupancy.

#### Action Space

| Action | Description |
|---|---|
| HOLD | Maintain the current traffic signal behavior |
| SWITCH | Request a transition to the opposing service phase |
| EXTEND | Request a controlled green extension when permitted |

All actions remain subject to the applicable safety supervisor.

#### Reward Design

The reward incorporates penalties associated with:

- Stopped vehicles.
- Waiting pedestrians.
- Stopped emergency vehicles.
- Congestion on the most heavily loaded incoming lane.

#### Comparative Evaluation

The evaluation framework compares learned policies with deterministic alternatives, including:

- Fixed-time control.
- Cooperative control.
- Combined emergency and pedestrian-aware rules.
- Always-switch baseline.
- Reinforcement learning.
- Reinforcement learning without forecasting.
- Reinforcement learning without inter-agent communication.

The purpose of these experiments is to investigate the contribution of forecasting, communication and learned decision-making, rather than assume that reinforcement learning necessarily outperforms rule-based control.

Design documentation: [Reinforcement Learning V2](docs/ut05/RL_V2_PLAN.md).

---

## 9. Interactive Demonstration Interface

The project includes a lightweight local web launcher for exploring the implemented traffic management strategies.

### Available Demonstrations

| Demonstration | Baseline | Intelligent Controller |
|---|---|---|
| Rush Hour | Fixed | Cooperative |
| Ambulance — Normal Traffic | Cooperative | Priority |
| Ambulance — Heavy Traffic | Cooperative | Priority |
| Pedestrian Crossing | Cooperative | Pedestrian-aware |
| Pedestrian Trade-off | Parameter sweep visualization | — |
| Reinforcement Learning | Combined rule-based control | RL agent |

### Interface Features

- Interactive simulation launching.
- Side-by-side synchronized scenario comparisons.
- Configurable simulation playback speed.
- Automatic SUMO GUI integration.
- Emergency vehicle highlighting.
- Pedestrian crossing visualization.
- Process management and simulation termination.
- Launch logging and error reporting.
- Offline operation.

The recorded launcher self-test successfully completed **11 out of 11 checks**.

More information: [Demonstration Launcher Guide](docs/ut05/LAUNCHER.md).

---

## 10. Technology Stack

| Category | Technologies |
|---|---|
| Programming | Python |
| Traffic Simulation | Eclipse SUMO, SUMO-GUI |
| Simulation Integration | TraCI, sumolib |
| Machine Learning | Scikit-learn, Random Forest, Histogram Gradient Boosting |
| Reinforcement Learning | PyTorch, Double DQN |
| Data Processing | Pandas, NumPy |
| Visualization | Matplotlib, Jupyter Notebook |
| Web Interface | Flask, HTML, CSS, JavaScript |
| Model Serialization | Joblib |
| Testing | Pytest |
| Version Control | Git, GitHub |
| Methodology | CRISP-DM |

---

## 11. Repository Structure

```text
multi-agent-urban-traffic/
│
├── config/                 # Simulation and dataset configuration
├── data/
│   ├── raw/                # Raw traffic observations
│   ├── processed/          # Supervised learning datasets
│   ├── manifests/          # Dataset metadata and integrity records
│   └── routes/             # Simulation route files
│
├── demand/                 # Traffic demand generation
├── network/                # SUMO road networks
├── routes/                 # Baseline traffic routes
│
├── src/
│   ├── traffic_data/       # Data collection and processing
│   ├── queue_prediction/   # Forecasting and inference
│   ├── multi_agent/        # Agents and adaptive signal control
│   └── ut05/               # Extended scenarios, RL and launcher
│
├── notebooks/
│   ├── UT03_CRISP_DM.ipynb
│   ├── UT03_CRISP_DM_Rebuilt.ipynb
│   ├── UT04_Intelligent_Multi_Agent_System.ipynb
│   └── UT05_Extended_Scenarios.ipynb
│
├── scripts/                # Simulation and experiment entry points
├── results/                # Models, metrics, plots and simulation outputs
├── tests/                  # Automated tests
├── docs/                   # Technical documentation
├── requirements.txt
└── README.md
```

---

## 12. Getting Started

### Prerequisites

- Python 3.10 or later (development environment: Python 3.12.12).
- Eclipse SUMO 1.28.0.
- SUMO binaries available on `PATH`.
- A configured `SUMO_HOME` environment variable.

Download SUMO from the [official website](https://eclipse.dev/sumo/).

### Clone the Repository

```bash
git clone https://github.com/bentanfousk/multi-agent-urban-traffic.git

cd multi-agent-urban-traffic
```

### Create a Virtual Environment

```bash
python -m venv .venv
```

Activate it on Windows:

```bash
source .venv/Scripts/activate
```

On Linux or macOS:

```bash
source .venv/bin/activate
```

### Install Dependencies

```bash
pip install -r requirements.txt
```

The existing requirements file covers the original SUMO environment. Additional dependencies are needed for the later machine learning, reinforcement learning and visualization components.

The recorded forecasting environment used:

```bash
pip install numpy==1.26.4 pandas==2.2.2 \
    scikit-learn==1.4.2 joblib==1.4.2
```

Additional project dependencies:

```bash
pip install matplotlib jupyter pytest flask torch
```

For the reinforcement learning component, refer to the [PyTorch installation guide](https://pytorch.org/get-started/locally/) for an installation compatible with your operating system and hardware.

### Verify SUMO Installation

```bash
sumo --version

python -c "import traci, sumolib; print('SUMO integration OK')"
```

---

## 13. Running the Project

### Launch the Interactive Interface

```bash
python scripts/ut05_launcher.py
```

Open the following address in your browser:

```text
http://127.0.0.1:8050
```

The launcher provides access to the available simulation demonstrations.

### Run a Baseline Simulation

```bash
python scripts/run_simulation.py --scenario medium --seed 42
```

### Run a Cooperative Rush-Hour Demonstration

```bash
python scripts/run_ut05_rush_hour_demo.py \
    --seed 50 \
    --mode cooperative
```

### Run an Emergency Vehicle Demonstration

```bash
python scripts/run_ut05_emergency.py \
    --demo \
    --scenario high \
    --seed 50 \
    --mode priority \
    --real-world
```

### Run a Pedestrian-Aware Demonstration

```bash
python scripts/run_ut05_peds.py \
    --demo \
    --ped-level high \
    --seed 50 \
    --mode ped_coop
```

### Run a Reinforcement Learning Demonstration

```bash
python scripts/run_ut05_rl_v2.py \
    --demo \
    --demand medium \
    --seed 50 \
    --mode rl
```

### Run Automated Tests

```bash
python -m pytest -q
```

---

## 14. Experimental Methodology

The project emphasizes structured and traceable experimental evaluation.

Key methodological elements include:

- Controlled simulation scenarios.
- Seed-based traffic demand generation.
- Run-level dataset separation.
- Baseline-driven model evaluation.
- Frozen forecasting model artifacts.
- Matched-seed controller comparisons.
- Reinforcement learning ablation experiments.
- Data quality and simulation incident monitoring.
- Experiment logging.
- Automated validation and testing.

Experimental outputs, evaluation tables and technical documentation are retained in the repository.

---

## 15. Notebooks and Documentation

### Jupyter Notebooks

| Notebook | Content |
|---|---|
| [Traffic Forecasting — CRISP-DM](notebooks/UT03_CRISP_DM.ipynb) | Data understanding, preparation, modeling and evaluation |
| [Rebuilt Forecasting Notebook](notebooks/UT03_CRISP_DM_Rebuilt.ipynb) | Consolidated forecasting workflow |
| [Intelligent Multi-Agent System](notebooks/UT04_Intelligent_Multi_Agent_System.ipynb) | Agent architecture, control policies and experimental comparisons |
| [Extended Traffic Scenarios](notebooks/UT05_Extended_Scenarios.ipynb) | Emergency vehicles, pedestrian management and reinforcement learning |

### Technical Documentation

- [Simulation Environment Report](docs/UT-01_Completion_Report.md)
- [Data Engineering Report](docs/UT02_COMPLETION_REPORT.md)
- [Dataset Dictionary](docs/ut02_data_dictionary.md)
- [Forecasting Evaluation](docs/ut03_final_test_report.md)
- [Forecasting Inference Interface](docs/ut03_ut04_forecasting_interface.md)
- [Multi-Agent Architecture](docs/ut05/ARCHITECTURE_BRIEF.md)
- [Reinforcement Learning Design](docs/ut05/RL_V2_PLAN.md)
- [Interactive Demonstration Guide](docs/ut05/LAUNCHER.md)

---

## 16. Limitations and Future Work

This project is an academic simulation-based implementation rather than a production traffic management system.

Current limitations include:

- Evaluation on a relatively small synthetic urban network.
- Forecasting models trained under fixed-time signal control.
- Reduced forecasting accuracy under extreme queue saturation.
- Limited independent simulation runs in the forecasting test set.
- Simulation collision and teleport events under certain demand conditions.
- Dependence on predefined simulation configurations.
- No validation using real-world traffic infrastructure.

Potential future developments include:

- Larger and more realistic urban road networks.
- Integration of real-world traffic sensor data.
- Action-conditioned traffic forecasting.
- Improved handling of extreme congestion and distribution shifts.
- More advanced multi-agent reinforcement learning algorithms.
- Expanded safety validation and robustness testing.
- Real-time traffic management dashboards.

---


## Keywords

Intelligent Transportation Systems · Multi-Agent Systems · Reinforcement Learning · Machine Learning · Time-Series Forecasting · Traffic Optimization · Smart Cities · Deep Q-Networks · Cooperative Agents · Emergency Vehicle Prioritization · Pedestrian Safety · SUMO · TraCI · Python · PyTorch · CRISP-DM
