"""
Provisions an EC2 instance for MCP benchmark.
Uses boto3 to launch instance + bootstrap with user-data.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import boto3
from botocore.exceptions import ClientError
import click

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from servers.registry_tools import build_ec2_route_configs, build_ec2_template, load_registry

EC2_INSTANCE_TYPES: dict[str, str] = {
    "G_micro": "t3.micro",
    "G_small": "t3.small",
}

EC2_INSTANCE_ARCH: dict[str, str] = {
    "t3.micro": "x86_64",
    "t3.small": "x86_64",
}

EC2_AMI_SSM_PARAMS: dict[str, str] = {
    "x86_64": "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-6.1-x86_64",
    "arm64": "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-6.1-arm64",
}

POC_SLUGS: tuple[str, ...] = (
    "math-mcp",
    "fruityvice-mcp",
    "weather_mcp",
    "mcp-server-nationalparks",
    "wikipedia-mcp",
    "okx-mcp",
    "huggingface-mcp-server",
    "paper-search-mcp",
    "nasa-mcp",
    "biomcp",
)

USER_DATA_TEMPLATE = """#!/bin/bash
set -euo pipefail
exec > /var/log/mcp-setup.log 2>&1

# Install Node.js 20
curl -fsSL https://rpm.nodesource.com/setup_20.x | bash -
yum install -y nodejs git

# Install PM2
npm install -g pm2

# Clone project (shallow to reduce download size)
git clone --depth 1 --filter=blob:none {repo_url} /app
cd /app
{sparse_setup}

# Install servers
bash servers/{install_script}

# Build wrapper
cd wrapper && npm ci && npm run build && cd ..

# Write server config
cat > /app/ec2-server-config.json << 'CONFIGEOF'
{server_configs_json}
CONFIGEOF

# Start EC2 benchmark server
{server_env_exports}
export PORT=3000
pm2 start {server_entrypoint} -i {workers} --name mcp-bench
pm2 save
pm2 startup
"""

def _rewrite_command_for_ec2(command: str) -> str:
    normalized = command.strip()
    if not normalized:
        return normalized
    return normalized.replace(" servers/", " /app/servers/")


def _rewrite_route_configs_for_ec2(
    route_configs: dict[str, list[dict[str, str]]],
) -> dict[str, list[dict[str, str]]]:
    rewritten: dict[str, list[dict[str, str]]] = {}
    for route_name, configs in route_configs.items():
        rewritten[route_name] = [
            {"name": item["name"], "command": _rewrite_command_for_ec2(item["command"])}
            for item in configs
        ]
    return rewritten


def _load_server_configs(registry_path: Path, profile: str) -> list[dict[str, str]]:
    raw = json.loads(registry_path.read_text(encoding="utf-8"))
    servers_raw = raw.get("servers", [])
    if not isinstance(servers_raw, list):
        raise ValueError("Registry file is missing servers list")

    if profile == "poc":
        allowed = set(POC_SLUGS)
    else:
        allowed = None

    configs: list[dict[str, str]] = []
    for entry in servers_raw:
        if not isinstance(entry, dict):
            continue
        slug = str(entry.get("slug", "")).strip()
        if not slug:
            continue
        if allowed is not None and slug not in allowed:
            continue
        start_commands = entry.get("start_commands", [])
        if not isinstance(start_commands, list) or not start_commands:
            continue
        first_cmd = str(start_commands[0]).strip()
        if not first_cmd:
            continue
        configs.append({"name": slug, "command": _rewrite_command_for_ec2(first_cmd)})

    if profile == "poc":
        rank = {slug: idx for idx, slug in enumerate(POC_SLUGS)}
        configs.sort(key=lambda item: rank.get(item["name"], 999))
    else:
        configs.sort(key=lambda item: item["name"])
    return configs


@click.command()
@click.option("--config-name", type=click.Choice(["G_micro", "G_small"]), required=True)
@click.option("--repo-url", type=str, required=True, help="Git repo URL for project")
@click.option("--key-name", type=str, required=True, help="EC2 key pair name")
@click.option("--harness-ip", type=str, required=True, help="Harness machine public IPv4 address")
@click.option(
    "--server-profile",
    type=click.Choice(["poc", "all"]),
    default="poc",
    show_default=True,
    help="Which registry server set to provision on EC2.",
)
@click.option(
    "--registry-path",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    default=Path("servers/registry.yaml"),
    show_default=True,
    help="Path to registry file (JSON-compatible YAML).",
)
@click.option(
    "--vpc-id",
    type=str,
    default=None,
    help="Optional VPC ID. If omitted, uses the default VPC.",
)
@click.option(
    "--sparse-checkout/--no-sparse-checkout",
    default=True,
    show_default=True,
    help="Only checkout runtime paths (servers/, wrapper/) instead of the full repo.",
)
@click.option(
    "--sparse-paths",
    type=str,
    default="servers wrapper requirements.txt pyproject.toml",
    show_default=True,
    help="Space-delimited list of paths to include when --sparse-checkout is enabled.",
)
@click.option(
    "--transport",
    type=click.Choice(["legacy_http", "mcp"]),
    default="legacy_http",
    show_default=True,
    help="EC2 transport to launch. mcp exposes /mcp and /{tier}/mcp for the current harness.",
)
@click.option(
    "--layout",
    type=click.Choice(["shared", "tiered", "both"]),
    default="both",
    show_default=True,
    help="For MCP transport: expose one shared 30-server route, tiered routes, or both.",
)
def provision(
    config_name: str,
    repo_url: str,
    key_name: str,
    harness_ip: str,
    server_profile: str,
    registry_path: Path,
    vpc_id: str | None,
    sparse_checkout: bool,
    sparse_paths: str,
    transport: str,
    layout: str,
) -> None:
    """Launch and configure an EC2 instance for MCP benchmarking."""
    ec2 = boto3.client("ec2", region_name="us-east-1")
    ssm = boto3.client("ssm", region_name="us-east-1")
    instance_type = EC2_INSTANCE_TYPES[config_name]
    workers = 2 if "micro" in instance_type else 4
    registry_servers = load_registry(registry_path)
    if transport == "mcp":
        lambda_template_path = PROJECT_ROOT / "sam" / "poc" / "template.yaml"
        route_configs = build_ec2_route_configs(
            registry_servers,
            profile=server_profile,
            layout=layout,
            template_path=lambda_template_path,
        )
        if not any(route_configs.values()):
            raise click.ClickException(
                f"No route configs resolved from {registry_path} for profile '{server_profile}' and layout '{layout}'"
            )
        rewritten_route_configs = _rewrite_route_configs_for_ec2(route_configs)
        server_configs_json = json.dumps(rewritten_route_configs)
        server_env_exports = "export MCP_ROUTE_CONFIGS=$(cat /app/ec2-server-config.json)"
        server_entrypoint = "wrapper/dist/ec2-mcp-server.js"
    else:
        server_configs = _load_server_configs(registry_path, profile=server_profile)
        if not server_configs:
            raise click.ClickException(
                f"No server configs resolved from {registry_path} for profile '{server_profile}'"
            )
        server_configs_json = json.dumps(server_configs)
        server_env_exports = "export MCP_SERVER_CONFIGS=$(cat /app/ec2-server-config.json)"
        server_entrypoint = "wrapper/dist/ec2-http-server.js"

    instance_arch = EC2_INSTANCE_ARCH.get(instance_type, "x86_64")
    ami_param = ssm.get_parameter(
        Name=EC2_AMI_SSM_PARAMS[instance_arch]
    )
    ami_id = ami_param["Parameter"]["Value"]

    if not vpc_id:
        vpcs = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}]).get("Vpcs", [])
        if not vpcs:
            raise click.ClickException("No default VPC found. Pass --vpc-id explicitly.")
        vpc_id = vpcs[0]["VpcId"]

    sg_name = "mcp-benchmark"
    try:
        sg = ec2.create_security_group(
            GroupName=sg_name,
            Description=f"MCP Benchmark {config_name}",
            VpcId=vpc_id,
        )
        sg_id = sg["GroupId"]
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "InvalidGroup.Duplicate":
            raise
        sg_lookup = ec2.describe_security_groups(
            Filters=[
                {"Name": "group-name", "Values": [sg_name]},
                {"Name": "vpc-id", "Values": [vpc_id]},
            ]
        ).get("SecurityGroups", [])
        if not sg_lookup:
            raise click.ClickException(
                f"Security group {sg_name} already exists but could not be resolved in VPC {vpc_id}."
            ) from error
        sg_id = sg_lookup[0]["GroupId"]

    ingress_rules = [
        {
            "IpProtocol": "tcp",
            "FromPort": 3000,
            "ToPort": 3000,
            "IpRanges": [{"CidrIp": f"{harness_ip}/32"}],
        },
        {
            "IpProtocol": "tcp",
            "FromPort": 22,
            "ToPort": 22,
            "IpRanges": [{"CidrIp": f"{harness_ip}/32"}],
        },
    ]
    try:
        ec2.authorize_security_group_ingress(GroupId=sg_id, IpPermissions=ingress_rules)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "InvalidPermission.Duplicate":
            raise

    sparse_setup = ""
    if sparse_checkout:
        sparse_paths_list = " ".join(path for path in sparse_paths.split() if path.strip())
        if not sparse_paths_list:
            raise click.ClickException("--sparse-paths is empty while --sparse-checkout is enabled")
        sparse_setup = "\n".join(
            [
                "# Enable sparse checkout for runtime paths",
                "git sparse-checkout init --cone",
                f"git sparse-checkout set {sparse_paths_list}",
            ]
        )

    user_data = USER_DATA_TEMPLATE.format(
        repo_url=repo_url,
        install_script="install-all.sh" if server_profile == "all" else "install-poc.sh",
        server_configs_json=server_configs_json,
        server_env_exports=server_env_exports,
        server_entrypoint=server_entrypoint,
        sparse_setup=sparse_setup,
        workers=workers,
    )

    response = ec2.run_instances(
        ImageId=ami_id,
        InstanceType=instance_type,
        KeyName=key_name,
        MinCount=1,
        MaxCount=1,
        SecurityGroupIds=[sg_id],
        UserData=user_data,
        TagSpecifications=[
            {
                "ResourceType": "instance",
                "Tags": [
                    {"Key": "Name", "Value": "mcp-benchmark"},
                    {"Key": "Project", "Value": "mcp-benchmark"},
                ],
            }
        ],
    )

    instance_id = response["Instances"][0]["InstanceId"]
    click.echo(f"Launched {instance_id} ({instance_type}). Waiting for running state...")
    waiter = ec2.get_waiter("instance_running")
    waiter.wait(InstanceIds=[instance_id])

    desc = ec2.describe_instances(InstanceIds=[instance_id])
    public_ip = desc["Reservations"][0]["Instances"][0].get("PublicIpAddress")
    click.echo(f"Instance running. Public IP: {public_ip}")
    click.echo(f"Endpoint will be: http://{public_ip}:3000")
    click.echo("Wait ~5 minutes for user-data script to complete.")
    if transport == "mcp":
        if layout in {"shared", "both"}:
            click.echo(f"Shared MCP endpoint: http://{public_ip}:3000/mcp")
            click.echo(f"Shared health check: curl http://{public_ip}:3000/health")
        if layout in {"tiered", "both"}:
            click.echo(f"Tiered MCP endpoints: http://{public_ip}:3000/light/mcp  http://{public_ip}:3000/medium/mcp  http://{public_ip}:3000/heavy/mcp")
            click.echo(f"Tiered health check: curl http://{public_ip}:3000/light/health")
        click.echo(
            "MCP route health helper: "
            f"python orchestrator/ec2_mcp_health.py --endpoint http://{public_ip}:3000 --layout {layout}"
        )
    else:
        click.echo(f"Health check: curl http://{public_ip}:3000/light/health")

    endpoint_file = Path(f"results/{config_name}_endpoint.json")
    endpoint_file.parent.mkdir(parents=True, exist_ok=True)
    local_template_path: str | None = None
    local_template_paths: dict[str, str] | None = None
    local_route_config_path: str | None = None
    if transport == "mcp":
        route_config_path = Path(f"results/{config_name}_ec2_route_config_{layout}.json")
        route_config_path.write_text(
            json.dumps(
                {
                    "generated_at": None,
                    "profile": server_profile,
                    "layout": layout,
                    "route_configs": route_configs,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        template_path = Path(f"results/{config_name}_ec2_template_{layout}.yaml")
        template_path.write_text(
            build_ec2_template(
                registry_servers,
                profile=server_profile,
                layout=layout,
                template_path=lambda_template_path,
            ),
            encoding="utf-8",
        )
        local_route_config_path = str(route_config_path)
        local_template_path = str(template_path)
        if layout == "both":
            shared_template_path = Path(f"results/{config_name}_ec2_template_shared.yaml")
            shared_template_path.write_text(
                build_ec2_template(
                    registry_servers,
                    profile=server_profile,
                    layout="shared",
                    template_path=lambda_template_path,
                ),
                encoding="utf-8",
            )
            tiered_template_path = Path(f"results/{config_name}_ec2_template_tiered.yaml")
            tiered_template_path.write_text(
                build_ec2_template(
                    registry_servers,
                    profile=server_profile,
                    layout="tiered",
                    template_path=lambda_template_path,
                ),
                encoding="utf-8",
            )
            local_template_paths = {
                "shared": str(shared_template_path),
                "tiered": str(tiered_template_path),
            }

    endpoint_file.write_text(
        json.dumps(
            {
                "config": config_name,
                "server_profile": server_profile,
                "transport": transport,
                "layout": layout if transport == "mcp" else None,
                "server_count": sum(len(configs) for configs in route_configs.values()) if transport == "mcp" else len(server_configs),
                "instance_id": instance_id,
                "instance_type": instance_type,
                "public_ip": public_ip,
                "endpoint": f"http://{public_ip}:3000",
                "security_group_id": sg_id,
                "local_route_config_path": local_route_config_path,
                "local_template_path": local_template_path,
                "local_template_paths": local_template_paths,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    provision()
