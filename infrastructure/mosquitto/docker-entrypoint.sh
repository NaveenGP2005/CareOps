#!/bin/sh
set -eu

PASSWD_FILE="/tmp/mosquitto_passwd"
ACL_FILE="/tmp/acl.conf"

: "${MQTT_USER:?MQTT_USER must be set}"
: "${MQTT_PASS:?MQTT_PASS must be set}"
: "${MQTT_SIM_USER:?MQTT_SIM_USER must be set}"
: "${MQTT_SIM_PASS:?MQTT_SIM_PASS must be set}"
: "${MQTT_ROVER_USER:?MQTT_ROVER_USER must be set}"
: "${MQTT_ROVER_PASS:?MQTT_ROVER_PASS must be set}"

umask 077
rm -f "$PASSWD_FILE" "$ACL_FILE"
mosquitto_passwd -c -b "$PASSWD_FILE" "$MQTT_USER" "$MQTT_PASS" >/dev/null
mosquitto_passwd -b "$PASSWD_FILE" "$MQTT_SIM_USER" "$MQTT_SIM_PASS" >/dev/null
mosquitto_passwd -b "$PASSWD_FILE" "$MQTT_ROVER_USER" "$MQTT_ROVER_PASS" >/dev/null
cp /mosquitto/config/acl.conf "$ACL_FILE"

if [ "$(id -u)" -eq 0 ]; then
  chown mosquitto:mosquitto "$PASSWD_FILE" "$ACL_FILE"
fi
chmod 0600 "$PASSWD_FILE" "$ACL_FILE"

exec /usr/sbin/mosquitto -c /mosquitto/config/mosquitto.conf

