"""A skill vocabulary: one canonical name per skill, with the spellings job posts use."""
from __future__ import annotations

import re
from functools import lru_cache

# canonical: extra spellings. Matching ignores case except for names in CASED.
VOCAB: dict[str, list[str]] = {
    "Python": [], "SQL": [], "R": [], "Java": [], "JavaScript": [], "TypeScript": [], "Scala": [],
    "C++": [], "C#": [], "Go": ["Golang"], "Rust": [], "MATLAB": [], "SAS": [], "Bash": ["shell scripting"],
    "Pandas": [], "NumPy": [], "SciPy": [], "Scikit-learn": ["sklearn", "scikit learn"], "XGBoost": [],
    "LightGBM": [], "PyTorch": [], "TensorFlow": [], "Keras": [], "JAX": [], "Hugging Face": ["huggingface"],
    "Machine Learning": ["ML"], "Deep Learning": ["neural networks"],
    "NLP": ["natural language processing"], "Computer Vision": [], "Reinforcement Learning": [],
    "Statistics": ["statistical analysis", "statistical modeling", "statistical methods", "statistical"],
    "A/B Testing": ["ab testing", "a/b tests", "experimentation", "experiment design", "experimental design"],
    "Forecasting": ["time series", "time-series"], "Classification": [], "Causal Inference": [],
    "Recommendation Systems": ["recommender systems", "recommendation system", "recommender system"],
    "LLMs": ["LLM", "large language models", "large language model"],
    "Generative AI": ["genai", "gen ai", "gen-ai"], "RAG": ["retrieval-augmented generation", "retrieval augmented generation", "retrieval-augmented"],
    "LangChain": [], "LlamaIndex": [], "Prompt Engineering": [], "Fine-tuning": ["fine tuning", "finetuning", "fine-tuned", "fine-tune"],
    "AI Agents": ["agentic", "llm agents"], "LLM Evaluation": ["model evaluation", "llm evals"],
    "Vector Databases": ["vector database", "vector db", "vector store", "vector search", "FAISS", "Pinecone", "Weaviate", "pgvector"],
    "Spark": ["PySpark", "Apache Spark"], "Kafka": [], "Airflow": [], "dbt": [], "Hadoop": [], "Hive": [], "Flink": [], "Databricks": [],
    "Snowflake": [], "BigQuery": [], "Redshift": [], "PostgreSQL": ["Postgres"], "MySQL": [], "MongoDB": [], "Redis": [],
    "Elasticsearch": [], "NoSQL": [], "ETL": ["ELT"], "Data Pipelines": ["data pipeline"], "Data Modeling": ["data modelling", "data models", "dimensional modeling"],
    "Data Warehousing": ["data warehouse", "data warehouses"], "Data Quality": ["data validation"], "Data Governance": [],
    "AWS": ["amazon web services"], "GCP": ["google cloud"], "Azure": [], "SageMaker": [], "Vertex AI": [],
    "Docker": ["containerization"], "Kubernetes": ["k8s"], "Terraform": [], "CI/CD": ["continuous integration"], "Git": ["GitHub", "GitLab"],
    "Linux": [], "MLOps": ["ml ops"], "MLflow": [], "Kubeflow": [],
    "REST APIs": ["REST API", "RESTful"], "FastAPI": [], "Flask": [], "Django": [], "React": [], "Node.js": ["nodejs"], "Spring": ["spring boot"],
    "GraphQL": [], "Microservices": [], "Distributed Systems": [],
    "Tableau": [], "Power BI": ["powerbi"], "Looker": [], "Excel": [], "Data Visualization": ["data visualisation", "dashboards", "dashboarding"],
    "Cisco": ["Catalyst", "IOS-XE", "IOS XE", "NX-OS", "CCNA", "CCNP"], "Juniper": ["Junos", "Juniper Junos"], "Arista": [], "Palo Alto": ["PAN-OS"], "Fortinet": ["FortiGate", "FortiOS"], "Meraki": [],
    "Routing and Switching": ["routing & switching", "routers and switches", "switches and routers", "routing protocols", "switching and routing"],
    "BGP": [], "OSPF": [], "EIGRP": [], "MPLS": [], "HSRP": ["VRRP"], "VXLAN": ["EVPN"], "SD-WAN": ["SDWAN"], "TCP/IP": ["TCP / IP"],
    "VLANs": ["VLAN"], "STP": ["spanning tree"], "EtherChannel": ["LACP", "port channel"], "LAN/WAN": ["LAN", "WAN", "LANs", "WANs"],
    "Wireless": ["Wi-Fi", "WiFi", "WLAN", "802.11"], "VPN": ["VPNs", "IPsec"], "Firewalls": ["firewall"], "ACLs": ["ACL", "access control lists", "access control list"],
    "NAT": ["NAT/PAT"], "DNS": [], "DHCP": [], "QoS": ["quality of service"], "Port Security": [], "802.1X": ["RADIUS", "TACACS", "TACACS+", "Cisco ISE"], "VoIP": [],
    "Network Security": [], "Network Monitoring": ["SNMP", "NetFlow"], "Network Automation": [], "Wireshark": ["packet capture", "packet captures", "tcpdump", "packet analysis"],
    "SolarWinds": [], "Nagios": [], "Nmap": [], "GNS3": [], "Packet Tracer": [], "Ansible": [], "Active Directory": [], "Windows Server": [], "VMware": [],
    "Structured Cabling": ["cabling"], "Network Documentation": ["network diagrams", "topology diagrams"], "Troubleshooting": ["troubleshoot"], "InfiniBand": ["RoCE", "RDMA"],
    "AutoCAD": [], "Visio": [], "Subnetting": ["IP addressing", "subnets"], "OSI Model": ["OSI layers", "OSI reference model", "OSI"], "HTTP": ["HTTPS"], "Ethernet": [],
    "5G": ["5G NR"], "LTE": ["4G"], "RAN": ["O-RAN", "Open RAN", "radio access network"], "IoT": ["IIoT", "internet of things"], "Bluetooth": ["BLE"], "MQTT": [], "Zigbee": [],
    "Satellite Communications": ["satcom", "satellite communication", "satellite networks"], "RF": ["radio frequency"], "Transmission Lines": ["transmission line"],
    "Optical Networking": ["DWDM", "fiber optic", "fiber optics", "optical transport"], "Embedded Systems": ["embedded software", "firmware"], "RTOS": ["real-time operating system", "real-time operating systems", "real time operating systems"],
    "Jupyter": ["Google Colab"], "Operating Systems": ["operating system"], "Computer Architecture": [],
    "Communication": ["communicate", "communicator"], "Stakeholder Management": ["stakeholders", "cross-functional"], "Agile": ["scrum"],
    "Leadership": ["mentoring"], "Problem Solving": ["problem-solving"],
}
# Ordinary English words, so they count only with this exact capitalisation.
CASED = {"RAN", "RF", "OSI", "LTE", "Ethernet", "Catalyst", "NAT", "STP", "LAN", "WAN", "LANs", "WANs", "ACL", "ACLs", "ISE", "RADIUS", "R", "Go", "Excel", "Spring", "React", "Rust", "Spark", "Hive", "Looker", "Flask", "SAS", "Git", "ML", "RAG", "Airflow", "Snowflake", "JAX", "Scala"}
# Useful in an interview, but too vague to count as a technical match.
SOFT = {"Troubleshooting", "Communication", "Stakeholder Management", "Agile", "Leadership", "Problem Solving"}


def _compile(name: str) -> re.Pattern:
    body = re.escape(name).replace(r"\ ", r"[\s-]+")
    flags = 0 if name in CASED else re.I
    extra = ""
    if name == "R":
        extra = r"(?!\s*&|&|\s+and\s+D\b|')"
    if name == "Go":
        extra = r"(?!\s+(?:to|above|beyond|the|further|live|ahead|deep|on)\b|-)"
    return re.compile(rf"(?<![\w+#./&-]){body}(?![\w+#]){extra}", flags)


_PATTERNS = {c: [_compile(n) for n in [c, *alts]] for c, alts in VOCAB.items()}
_ALIASES = {n.lower(): c for c, alts in VOCAB.items() for n in [c, *alts]}


def canonical(name: str) -> str:
    return _ALIASES.get(name.strip().lower(), name.strip())


@lru_cache(maxsize=4096)
def _find(text: str) -> tuple[str, ...]:
    hits = []
    for canon, pats in _PATTERNS.items():
        pos = [m.start() for p in pats if (m := p.search(text))]
        if pos:
            hits.append((min(pos), canon))
    return tuple(c for _, c in sorted(hits))


def find_skills(text: str) -> list[str]:
    """Canonical skills named in the text, in order of first mention."""
    return list(_find(text))


def mentions(text: str, skill: str) -> bool:
    """Whether a skill, known to the vocabulary or not, is named in the text."""
    c = canonical(skill)
    pats = _PATTERNS.get(c) or [_compile(c)]
    return any(p.search(text) for p in pats)
