#!/bin/bash
# Starts the Kafka container once Zookeeper has forgotten the previous broker (docker-compose.yml).
#
# After a hard stop (power loss, or a shutdown that ran out of time) Zookeeper still lists the old
# broker for up to 18 s. Kafka started in that time exits with NodeExists, and `docker compose up -d`
# then gives up on everything that waits for Kafka. So wait for the old entry to expire first, for
# about a minute at most: past that, start anyway and let Kafka report the problem.
while [ "$SECONDS" -lt 60 ]; do
    answer=$(timeout 15 zookeeper-shell "$KAFKA_ZOOKEEPER_CONNECT" ls /brokers/ids 2>&1)
    # A new installation: nothing has ever registered.
    [[ "$answer" == *"Node does not exist"* ]] && break
    if brokers=$(grep -E '^\[[0-9, ]*\]$' <<<"$answer"); then # such as [1], or [] once it expired
        [[ " ${brokers//[^0-9]/ } " == *" $KAFKA_BROKER_ID "* ]] || break
        echo "Waiting for the previous broker's registration to expire"
    else
        echo "Waiting for Zookeeper"
    fi
    sleep 2
done
exec /etc/confluent/docker/run
