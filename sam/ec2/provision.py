"""
Provisions an EC2 instance for MCP benchmark.
Uses boto3 to launch instance + bootstrap with user-data.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import boto3
import click

EC2_INSTANCE_TYPES: dict[str, str] = {
    "G_micro": "t3.micro",
    "G_small": "t3.small",
}

USER_DATA_TEMPLATE = """#!/bin/bash
set -euo pipefail
exec > /var/log/mcp-setup.log 2>&1

# Install Node.js 20
curl -fsSL https://rpm.nodesource.com/setup_20.x | bash -
yum install -y nodejs git

# Install PM2
npm install -g pm2

# Clone project
git clone --depth 1 {repo_url} /app
cd /app

# Install PoC servers
bash servers/install-poc.sh

# Build wrapper
cd wrapper && npm ci && npm run build && cd ..

# Write server config
cat > /app/ec2-server-config.json << 'CONFIGEOF'
{server_configs_json}
CONFIGEOF

# Start EC2 HTTP server
export MCP_SERVER_CONFIGS=$(cat /app/ec2-server-config.json)
export PORT=3000
pm2 start wrapper/dist/ec2-http-server.js -i {workers} --name mcp-bench
pm2 save
pm2 startup
"""

SERVER_CONFIGS: list[dict[str, str]] = [
    {"name": "math-mcp", "command": "node /app/servers/math-mcp/build/index.js"},
    {"name": "fruityvice-mcp", "command": "node /app/servers/fruityvice-mcp/build/index.js"},
    {"name": "weather_mcp", "command": "node /app/servers/weather_mcp/build/index.js"},
    {
        "name": "mcp-server-nationalparks",
        "command": "node /app/servers/mcp-server-nationalparks/build/index.js",
    },
    {"name": "wikipedia-mcp", "command": "node /app/servers/wikipedia-mcp/build/index.js"},
    {"name": "okx-mcp", "command": "node /app/servers/okx-mcp/build/index.js"},
    {
        "name": "huggingface-mcp-server",
        "command": "node /app/servers/huggingface-mcp-server/build/index.js",
    },
    {"name": "paper-search-mcp", "command": "node /app/servers/paper-search-mcp/build/index.js"},
    {"name": "nasa-mcp", "command": "node /app/servers/nasa-mcp/build/index.js"},
    {"name": "biomcp", "command": "node /app/servers/biomcp/build/index.js"},
]


@click.command()
@click.option("--config-name", type=click.Choice(["G_micro", "G_small"]), required=True)
@click.option("--repo-url", type=str, required=True, help="Git repo URL for project")
@click.option("--key-name", type=str, required=True, help="EC2 key pair name")
@click.option("--harness-ip", type=str, required=True, help="Harness machine public IPv4 address")
def provision(config_name: str, repo_url: str, key_name: str, harness_ip: str) -> None:
    """Launch and configure an EC2 instance for MCP benchmarking."""
    ec2 = boto3.client("ec2", region_name="us-east-1")
    ssm = boto3.client("ssm", region_name="us-east-1")
    instance_type = EC2_INSTANCE_TYPES[config_name]
    workers = 2 if "micro" in instance_type else 4

    ami_param = ssm.get_parameter(
        Name="/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-6.1-arm64"
    )
    ami_id = ami_param["Parameter"]["Value"]

    sg = ec2.create_security_group(
        GroupName=f"mcp-bench-{config_name}",
        Description=f"MCP Benchmark {config_name}",
    )
    sg_id = sg["GroupId"]
    ec2.authorize_security_group_ingress(
        GroupId=sg_id,
        IpPermissions=[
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
        ],
    )

    user_data = USER_DATA_TEMPLATE.format(
        repo_url=repo_url,
        server_configs_json=json.dumps(SERVER_CONFIGS),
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
                    {"Key": "Name", "Value": f"mcp-bench-{config_name}"},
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
    click.echo(f"Health check: curl http://{public_ip}:3000/light/health")

    endpoint_file = Path(f"results/{config_name}_endpoint.json")
    endpoint_file.parent.mkdir(parents=True, exist_ok=True)
    endpoint_file.write_text(
        json.dumps(
            {
                "config": config_name,
                "instance_id": instance_id,
                "instance_type": instance_type,
                "public_ip": public_ip,
                "endpoint": f"http://{public_ip}:3000",
                "security_group_id": sg_id,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    provision()
