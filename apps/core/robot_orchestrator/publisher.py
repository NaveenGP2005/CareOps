"""MQTT QoS 1 rover command publisher using `careops_core` credentials."""

import json
import logging
from typing import Any

import aiomqtt

from apps.core.config import Settings
from careops_schemas import robot_commands_topic

logger = logging.getLogger("careops.robot_orchestrator.publisher")


async def publish_robot_command(
    settings: Settings,
    *,
    hospital_id: str,
    robot_code: str,
    command: dict[str, Any],
) -> bool:
    """Publish one command JSON envelope to `careops/v1/{h}/robots/{r}/commands`."""
    if not settings.MQTT_HOST:
        return False
    mqtt_pass = settings.MQTT_PASS.get_secret_value() if settings.MQTT_PASS else None
    topic = robot_commands_topic(hospital_id, robot_code)
    try:
        async with aiomqtt.Client(
            hostname=settings.MQTT_HOST,
            port=settings.MQTT_PORT,
            username=settings.MQTT_USER,
            password=mqtt_pass,
            protocol=aiomqtt.ProtocolVersion.V5,
        ) as client:
            await client.publish(topic, payload=json.dumps(command), qos=1)
        return True
    except Exception as exc:
        logger.warning("Failed publishing rover command to %s: %s", topic, exc)
        return False

