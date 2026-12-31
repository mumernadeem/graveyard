"""
Cost Estimation Check
Estimates the monthly cost of the resource requests in the manifests. This is a rough
number for orientation, not a bill.

Pricing can come from three sources (priority order):
1. User-provided pricing in .graveyard.yml (exact costs for their infra)
2. Provider presets (aws, gcp, azure, hetzner, digitalocean)
3. Fallback blended average rates
"""

HOURS_PER_MONTH = 730  # 365.25 * 24 / 12

# ─── Provider pricing presets (on-demand, general-purpose, 2026 rates) ──
PROVIDER_PRESETS = {
    "aws": {
        "name": "AWS (m6i/m7i average)",
        "vcpu_hour":  0.0384,     # ~$28.03/mo per vCPU
        "gb_ram_hour": 0.00512,   # ~$3.74/mo per GB
        "currency": "USD",
    },
    "gcp": {
        "name": "GCP (e2/n2 average)",
        "vcpu_hour":  0.0335,     # ~$24.46/mo per vCPU
        "gb_ram_hour": 0.00449,   # ~$3.28/mo per GB
        "currency": "USD",
    },
    "azure": {
        "name": "Azure (D-series average)",
        "vcpu_hour":  0.0384,     # ~$28.03/mo per vCPU
        "gb_ram_hour": 0.00512,   # ~$3.74/mo per GB
        "currency": "USD",
    },
    "hetzner": {
        "name": "Hetzner Cloud (CX/CPX)",
        "vcpu_hour":  0.0068,     # ~$4.96/mo per vCPU
        "gb_ram_hour": 0.0034,    # ~$2.48/mo per GB
        "currency": "EUR",
    },
    "digitalocean": {
        "name": "DigitalOcean (Droplets)",
        "vcpu_hour":  0.0119,     # ~$8.69/mo per vCPU
        "gb_ram_hour": 0.00595,   # ~$4.34/mo per GB
        "currency": "USD",
    },
    "linode": {
        "name": "Linode/Akamai",
        "vcpu_hour":  0.0109,     # ~$7.96/mo per vCPU
        "gb_ram_hour": 0.00545,   # ~$3.98/mo per GB
        "currency": "USD",
    },
    "blended": {
        "name": "Blended Average (AWS/GCP/Azure)",
        "vcpu_hour":  0.035,
        "gb_ram_hour": 0.0045,
        "currency": "USD",
    },
}


def get_pricing(check_cfg):
    """
    Resolve pricing rates from config. Priority:
    1. User-provided custom rates (vcpu_hour + gb_ram_hour)
    2. Provider preset name
    3. Fallback to blended average
    
    Config example in .graveyard.yml:
    
      cost:
        enabled: true
        provider: aws                    # Use a preset
        # OR provide your own rates:
        # vcpu_hour: 0.042
        # gb_ram_hour: 0.006
        # node_monthly: 150              # Or just total per-node cost
        # node_vcpus: 4
        # node_ram_gb: 16
        # currency: USD
        warn_threshold: 100
    """
    # Option 1: User provides per-node cost → derive per-resource rates
    if check_cfg.get("node_monthly"):
        node_cost = float(check_cfg["node_monthly"])
        node_vcpus = float(check_cfg.get("node_vcpus") or 4)
        node_ram_gb = float(check_cfg.get("node_ram_gb") or 16)
        currency = check_cfg.get("currency") or "USD"
        provider_name = "own price"

        # Distribute cost proportionally: 70% to CPU, 30% to RAM
        cpu_share = 0.7
        ram_share = 0.3
        vcpu_hour = (node_cost * cpu_share) / (node_vcpus * HOURS_PER_MONTH)
        gb_ram_hour = (node_cost * ram_share) / (node_ram_gb * HOURS_PER_MONTH)

        return {
            "name": f"{provider_name} (custom: ${node_cost:.0f}/mo per node, {node_vcpus}vCPU, {node_ram_gb}GB)",
            "vcpu_hour": vcpu_hour,
            "gb_ram_hour": gb_ram_hour,
            "currency": currency,
        }

    # Option 2: User provides exact hourly rates
    if check_cfg.get("vcpu_hour") and check_cfg.get("gb_ram_hour"):
        return {
            "name": "own prices",
            "vcpu_hour": float(check_cfg["vcpu_hour"]),
            "gb_ram_hour": float(check_cfg["gb_ram_hour"]),
            "currency": check_cfg.get("currency") or "USD",
        }

    # Option 3: Provider preset
    provider = str(check_cfg.get("provider", "blended")).lower().strip()
    if provider in PROVIDER_PRESETS:
        return PROVIDER_PRESETS[provider]

    # Fallback
    return PROVIDER_PRESETS["blended"]


def parse_cpu(cpu_str):
    """Convert K8s CPU string to vCPU float. e.g. '500m' -> 0.5, '2' -> 2.0"""
    cpu_str = str(cpu_str).strip().strip('"').strip("'")
    if cpu_str.endswith("m"):
        return float(cpu_str[:-1]) / 1000.0
    return float(cpu_str)


def parse_memory(mem_str):
    """Convert K8s memory string to GB float. e.g. '128Mi' -> 0.125, '1Gi' -> 1.0"""
    mem_str = str(mem_str).strip().strip('"').strip("'")

    multipliers = {
        "Ki": 1 / (1024 * 1024),
        "Mi": 1 / 1024,
        "Gi": 1,
        "Ti": 1024,
        "K":  1 / (1000 * 1000),
        "M":  1 / 1000,
        "G":  1,
        "T":  1000,
    }

    for suffix, mult in sorted(multipliers.items(), key=lambda x: -len(x[0])):
        if mem_str.endswith(suffix):
            return float(mem_str[:-len(suffix)]) * mult

    try:
        return float(mem_str) / (1024 ** 3)
    except ValueError:
        return 0.0


def calculate_monthly_cost(cpu_vcpu, memory_gb, replicas, pricing):
    """Calculate estimated monthly cost for a given resource allocation."""
    cpu_cost = cpu_vcpu * pricing["vcpu_hour"] * HOURS_PER_MONTH
    mem_cost = memory_gb * pricing["gb_ram_hour"] * HOURS_PER_MONTH
    per_pod = cpu_cost + mem_cost
    total = per_pod * replicas
    return per_pod, total


def run_cost_check(workloads, check_cfg):
    """
    Roughly estimate the monthly cost of the CPU and memory that the workloads request.
    It can warn, but it never blocks and never counts as a passed check.
    """
    if not workloads:
        return {"status": "SKIP", "message": "No workloads to estimate"}
    pricing = get_pricing(check_cfg)
    sign = "€" if pricing.get("currency") == "EUR" else "$"
    total, without = 0.0, []
    for w in workloads:
        copies = w["replicas"] if isinstance(w["replicas"], int) else 1
        for c in w["containers"]:
            requests = c["requests"]
            try:
                cpu, memory = parse_cpu(requests.get("cpu", 0)), parse_memory(requests.get("memory", 0))
            except ValueError:
                cpu = memory = 0
            if not cpu and not memory:
                without.append(f"{w['name']}/{c['name']}")
            total += calculate_monthly_cost(cpu, memory, copies, pricing)[1]
    if not total:
        return {"status": "SKIP", "message": "No resource requests, so there is nothing to estimate"}
    text = f"Rough estimate {sign}{total:.2f} a month [{pricing['name']}]"
    if without:
        text += f", without {', '.join(without)} (no requests)"
    limit = float(check_cfg.get("warn_threshold", 50))
    if total > limit:
        return {"status": "WARN", "message": f"{text}, more than {sign}{limit:g}"}
    return {"status": "PASS", "message": text}
