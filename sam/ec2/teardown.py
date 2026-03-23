"""Terminates EC2 instances and deletes security groups."""

from __future__ import annotations

import json
from pathlib import Path

import boto3
import click


@click.command()
@click.option("--config-name", type=click.Choice(["G_micro", "G_small"]), required=True)
def teardown(config_name: str) -> None:
    ec2 = boto3.client("ec2", region_name="us-east-1")
    endpoint_file = Path(f"results/{config_name}_endpoint.json")

    if not endpoint_file.exists():
        click.echo(f"No endpoint file for {config_name}")
        return

    info = json.loads(endpoint_file.read_text(encoding="utf-8"))
    instance_id = info["instance_id"]
    sg_id = info["security_group_id"]

    click.echo(f"Terminating {instance_id}...")
    ec2.terminate_instances(InstanceIds=[instance_id])
    waiter = ec2.get_waiter("instance_terminated")
    waiter.wait(InstanceIds=[instance_id])

    click.echo(f"Deleting security group {sg_id}...")
    ec2.delete_security_group(GroupId=sg_id)

    endpoint_file.unlink()
    click.echo(f"Teardown complete for {config_name}.")


if __name__ == "__main__":
    teardown()
