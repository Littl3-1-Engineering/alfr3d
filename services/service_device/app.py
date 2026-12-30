# Adapted for containerization: logging to stdout, MySQLdb to pymysql
"""Main application for the ALFR3D device service, managing device tracking and network scanning."""

# Standard libraries
import os
import sys
import time
import logging
from common import jsonutil  # noqa: E402
import threading
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

shutdown_event = threading.Event()

# Third-party libraries
import pymysql  # Changed from MySQLdb  # noqa: E402
from kafka import KafkaConsumer  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../common"))
from common import get_producer, get_kafka_url, ha_utils, st_utils, esphome_utils  # noqa: E402
from common import heartbeat  # noqa: E402
import hostname_discovery  # noqa: E402

# current path from which python is executed
CURRENT_PATH = os.path.dirname(__file__)

# Heartbeat file the Kafka consumer touches on every connect attempt and poll cycle.
# A stale heartbeat means the consumer is wedged (typically blocked in a connect at
# boot, racing the broker) even though the process itself is still alive -- the
# container HEALTHCHECK keys off this file. See common/heartbeat.py.
HEARTBEAT_PATH = "/tmp/device_heartbeat"

# set up logging
logger = logging.getLogger("DevicesLog")
log_level = os.environ.get("LOG_LEVEL", "INFO").upper()
logger.setLevel(getattr(logging, log_level))
formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
# Changed to stream handler for container logging
handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(formatter)
logger.addHandler(handler)

MYSQL_DATABASE = os.environ["MYSQL_DATABASE"]
MYSQL_DB = os.environ["MYSQL_NAME"]
MYSQL_USER = os.environ["MYSQL_USER"]
MYSQL_PSWD = os.environ["MYSQL_PSWD"]
ALFR3D_ENV_NAME = os.environ.get("ALFR3D_ENV_NAME")
LAN_IP_PREFIXES = tuple(p for p in os.environ.get("LAN_IP_PREFIXES", "192.,10.").split(",") if p)

producer = None
while producer is None:
    try:
        producer = get_producer()
        logger.info("Connected to Kafka")
    except Exception:
        logger.error("Failed to connect to Kafka, retrying in 5 seconds")
        time.sleep(5)


class Device:
    """
    Device Class for Alfr3d Users' devices
    """

    name = "unknown"
    IP = "0.0.0.0"
    MAC = "00:00:00:00:00:00"
    state = "offline"
    last_online = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    environment = ALFR3D_ENV_NAME
    user = "unknown"
    deviceType = "guest"

    # mandatory to pass MAC for robustness
    def create(self, mac):
        """
        Description:
            Add new device to the database with default parameters
        """
        logger.info("Creating a new device")
        db = pymysql.connect(
            host=MYSQL_DATABASE,
            user=MYSQL_USER,
            password=MYSQL_PSWD,
            database=MYSQL_DB,
        )
        cursor = db.cursor()
        cursor.execute("SELECT * from device WHERE MAC = %s", (mac,))
        data = cursor.fetchone()

        if data:
            logger.warning("device already exists.... aborting")
            db.close()
            return False

        logger.info("Creating a new DB entry for device with MAC: " + mac)
        db = pymysql.connect(
            host=MYSQL_DATABASE,
            user=MYSQL_USER,
            password=MYSQL_PSWD,
            database=MYSQL_DB,
        )
        cursor = db.cursor()
        try:
            cursor.execute(
                """
                SELECT s.id as state_id, dt.id as type_id, u.id as user_id, e.id as env_id
                FROM states s
                JOIN device_types dt ON 1=1
                JOIN user u ON 1=1
                JOIN environment e ON 1=1
                WHERE s.state = %s AND dt.type = %s AND u.username = %s AND e.name = %s
                """,
                (self.state, self.deviceType, self.user, self.environment),
            )
            result = cursor.fetchone()
            if not result:
                logger.error("Failed to get lookup IDs")
                db.rollback()
                db.close()
                return False

            devstate, devtype, usrid, envid = result

            cursor.execute(
                "INSERT INTO device(name, IP, MAC, last_online, state, device_type, user_id, "
                "environment_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    self.name,
                    self.IP,
                    self.MAC,
                    self.last_online,
                    devstate,
                    devtype,
                    usrid,
                    envid,
                ),
            )
            new_device_id = cursor.lastrowid
            db.commit()
        except pymysql.Error as e:
            logger.error(f"Database error creating device entry: {e}")
            db.rollback()
            db.close()
            return False

        db.close()
        if producer:
            event = {
                "id": f"device_created_{self.name}_{datetime.now().strftime('%Y%m%d%H%M%S')}",
                "type": "success",
                "message": f"New device {self.name} added to database",
                "time": datetime.now(timezone.utc).isoformat(),
                "subject_type": "device",
                "subject_id": str(new_device_id),
                "verb": "created",
            }
            producer.send("event-stream", jsonutil.dumps(event))
        logger.info("Device created successfully")
        return True

    def get(self, mac):
        """
        Description:
            Find device from DB by MAC
        """
        logger.info("Looking for device with MAC: " + mac)
        db = pymysql.connect(
            host=MYSQL_DATABASE,
            user=MYSQL_USER,
            password=MYSQL_PSWD,
            database=MYSQL_DB,
        )
        cursor = db.cursor()
        cursor.execute(
            """
            SELECT d.id, d.name, d.IP, d.MAC, d.state, d.last_online,
                   d.device_type, d.user_id, d.environment_id, u.username
            FROM device d
            LEFT JOIN user u ON d.user_id = u.id
            WHERE d.MAC = %s
            """,
            (mac,),
        )
        data = cursor.fetchone()

        if not data:
            logger.warning("Failed to find a device with MAC: " + self.MAC + " in the database")
            db.close()
            return False

        logger.info("Device found")
        logger.debug(data)
        print(data)  # DEBUG

        self.name = data[1]
        self.IP = data[2]
        self.MAC = data[3]
        self.state = data[4]
        self.last_online = data[5]
        self.deviceType = data[6]
        self.user = data[9] if data[9] else "unknown"
        self.environment = data[8]

        db.close()
        return True

    # update entire object in DB with latest values
    def update(self):
        """
        Description:
            Update a Device in DB
        """
        logger.info("Updating device")
        db = pymysql.connect(
            host=MYSQL_DATABASE,
            user=MYSQL_USER,
            password=MYSQL_PSWD,
            database=MYSQL_DB,
        )
        cursor = db.cursor()
        cursor.execute("SELECT * from device WHERE MAC = %s", (self.MAC,))
        data = cursor.fetchone()

        if not data:
            logger.warning("Failed to find a device with MAC: " + self.MAC + " in the database")
            db.close()
            return False

        logger.info("Device found")
        logger.debug(data)

        try:
            cursor.execute(
                """
                SELECT s.id as state_id, e.id as env_id
                FROM states s, environment e
                WHERE s.state = 'online' AND e.name = %s
                """,
                (ALFR3D_ENV_NAME,),
            )
            result = cursor.fetchone()
            if not result:
                logger.error("Failed to get lookup IDs")
                db.close()
                return False

            stateid, envid = result

            cursor.execute(
                "UPDATE device SET name = %s, IP = %s, last_online = %s, state = %s, "
                "environment_id = %s WHERE MAC = %s",
                (
                    self.name,
                    self.IP,
                    datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                    stateid,
                    envid,
                    self.MAC,
                ),
            )

            db.commit()

            # event = {
            #     "id": f"device_online_{self.name}_{datetime.now().strftime('%Y%m%d%H%M%S')}",
            #     "type": "info",
            #     "message": f"Device {self.name} came online",
            #     "time": datetime.now().strftime("%I:%M %p"),
            # }
            # producer.send("event-stream", json.dumps(event).encode("utf-8"))
        except pymysql.Error as e:
            logger.error(f"Database error updating device: {e}")
            db.rollback()
            db.close()
            return False

        db.close()
        logger.info("Updated device with MAC: " + self.MAC)
        return True

    # update entire object in DB with latest values
    def delete(self):
        """
        Description:
            Delete a Device from DB
        """
        logger.info("Deleting device")
        db = pymysql.connect(
            host=MYSQL_DATABASE,
            user=MYSQL_USER,
            password=MYSQL_PSWD,
            database=MYSQL_DB,
        )
        cursor = db.cursor()
        cursor.execute("SELECT * from device WHERE MAC = %s", (self.MAC,))
        data = cursor.fetchone()

        if not data:
            logger.warning("Failed to find a device with MAC: " + self.MAC + " in the database")
            db.close()
            return False

        logger.info("Device found")
        # logger.debug(data)

        try:
            cursor.execute("DELETE from device WHERE MAC = %s", (self.MAC,))
            db.commit()
        except pymysql.Error as e:
            logger.error(f"Database error deleting device: {e}")
            db.rollback()
            db.close()
            return False

        db.close()
        logger.info("Deleted device with MAC: " + self.MAC)
        return True


# Misses are retried on a slow cadence: many LAN devices (IoT, guests) never announce a name,
# and re-asking every 5 minute scan just burns timeouts.
HOSTNAME_MISS_TTL = 30 * 60
_hostname_misses: dict = {}


def resolve_hostname(ip: str) -> Optional[str]:
    """
    Resolve a hostname for a LAN IP (gateway PTR -> mDNS -> system resolver).
    """
    last_miss = _hostname_misses.get(ip)
    if last_miss is not None and time.monotonic() - last_miss < HOSTNAME_MISS_TTL:
        return None
    try:
        name = hostname_discovery.discover_hostname(ip)
    except Exception as e:
        logger.warning(f"Hostname discovery failed for {ip}: {e}")
        return None
    if name:
        _hostname_misses.pop(ip, None)
    else:
        _hostname_misses[ip] = time.monotonic()
    return name


def update_or_create_device(
    mac: str,
    ip: str,
    name: Optional[str] = None,
    resolve: Optional[Callable[[str], Optional[str]]] = None,
) -> str:
    """
    Update existing device or create new one in DB.

    ``resolve`` is called lazily, only when a name is actually needed: a new device, or an
    existing one still carrying the placeholder name. Devices that already have a name
    (including one a user set) are never renamed.
    """
    device = Device()
    exists = device.get(mac)

    if exists:
        logger.info("Updating device with MAC: " + mac)
        device.IP = ip
        if device.name in (None, "", Device.name):
            found = name or (resolve(ip) if resolve else None)
            if found:
                logger.info(f"Discovered hostname {found} for {mac}")
                device.name = found
        device.update()
        return "updated"
    else:
        logger.info("Creating a new DB entry for device with MAC: " + mac)
        device.IP = ip
        device.MAC = mac
        name = name or (resolve(ip) if resolve else None)
        if name:
            device.name = name
        device.create(mac)
        return "created"


def check_offline_devices():
    """
    Check for devices offline for more than 30 minutes and mark them offline.
    """
    db = pymysql.connect(
        host=MYSQL_DATABASE, user=MYSQL_USER, password=MYSQL_PSWD, database=MYSQL_DB
    )
    cursor = db.cursor()

    time_now = datetime.now(timezone.utc)
    cutoff_time = (time_now - timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")

    try:
        cursor.execute(
            """
            UPDATE device d
            JOIN states s_online ON d.state = s_online.id
            JOIN states s_offline ON s_offline.state = 'offline'
            SET d.state = s_offline.id
            WHERE s_online.state = 'online'
            AND (d.last_online < %s OR d.last_online IS NULL)
            """,
            (cutoff_time,),
        )
        db.commit()
        logger.info(f"Marked {cursor.rowcount} devices as offline")
    except Exception as e:
        logger.error(f"Error updating offline devices: {e}")
        db.rollback()

    db.close()


def check_lan():
    """
    Scans the local network for online devices using ARP, updates the database with device
    information, and marks devices as offline if they haven't been seen for more than 30 minutes.

    ARP Scan Logic:
    - Executes 'arp-scan --localnet' to perform an ARP scan on the local network.
    - Saves the scan results to a temporary file 'netclients.tmp'.
    - Parses the output to extract IP and MAC addresses from lines starting with '192.' or '10.'.

    Parsing:
    - Splits each relevant line by tab to separate IP and MAC.
    - Builds a dictionary mapping MAC addresses to IP addresses.
    - Resolves hostnames lazily (see hostname_discovery.py) for new or unnamed devices only.

    DB Updates:
    - For each discovered MAC, checks if the device exists in the database.
    - If the device exists, updates its IP address and last_online timestamp, setting state to
      'online'.
    - If the device does not exist, creates a new device entry with the MAC, IP, and
      resolved hostname (if available).
    - Sends Kafka events for device creation or coming online.

    Offline Checks:
    - Queries all devices in the database.
    - For devices marked as 'online', checks if the last_online time is more than 30 minutes ago.
    - If so, updates the device state to 'offline' and sends a Kafka event.
    - Cleans up the temporary scan file and triggers a 'refresh-all' Kafka message.
    """
    logger.info("Checking localnet for online devices")

    created_count = 0
    updated_count = 0

    # temporary file for storing results of network scan
    netclientsfile = os.path.join(
        os.path.join(os.getcwd(), os.path.dirname(__file__)), "netclients.tmp"
    )

    # find out which devices are online
    os.system(
        "arp-scan --localnet > " + netclientsfile
    )  # Removed sudo, assuming container runs as root or privileged

    netClients = open(netclientsfile, "r")
    netClientsMACs = []
    netClientsIPs = []

    # parse MAC and IP addresses
    for line in netClients:
        print(line)
        if not line.startswith(LAN_IP_PREFIXES):
            continue
        ret = line.split("\t")
        # parse MAC addresses from arp-scan run
        netClientsMACs.append(ret[1])
        # parse IP addresses from arp-scan run
        netClientsIPs.append(ret[0])

    # clean up and parse MAC&IP info
    netClients2 = {}
    for i in range(len(netClientsMACs)):
        netClients2[netClientsMACs[i]] = netClientsIPs[i]

    # find who is online and update DB status and last_online time
    for member in netClientsMACs:
        ip = netClients2[member]
        action = update_or_create_device(member, ip, resolve=resolve_hostname)
        if action == "created":
            created_count += 1
        elif action == "updated":
            updated_count += 1

    logger.info(f"Created {created_count} devices, updated {updated_count} devices.")

    check_offline_devices()

    logger.info("Cleaning up temporary files")
    os.system("rm -rf " + netclientsfile)

    if producer:
        producer.send("user", b"refresh-all")


if __name__ == "__main__":
    logger.info("Starting Alfr3d's device service")
    heartbeat.start_watchdog(HEARTBEAT_PATH, log=logger)
    consumer = None
    retry_count = 0
    while consumer is None and not shutdown_event.is_set():
        heartbeat.touch(HEARTBEAT_PATH)
        try:
            consumer = KafkaConsumer("device", bootstrap_servers=get_kafka_url())
            logger.info("Connected to Kafka device topic")
        except Exception:
            retry_count += 1
            wait_time = min(5 * (2 ** (retry_count - 1)), 60)
            logger.error(
                f"Failed to connect to Kafka device topic, " f"retrying in {wait_time} seconds"
            )
            shutdown_event.wait(wait_time)

    if shutdown_event.is_set():
        logger.info("Shutdown requested during connection attempt")
        sys.exit(0)

    esphome_utils.start_push_state_thread(shutdown_event)

    while not shutdown_event.is_set():
        heartbeat.touch(HEARTBEAT_PATH)
        messages = consumer.poll(timeout_ms=1000)
        for topic_partition, msgs in messages.items():
            for message in msgs:
                try:
                    data = jsonutil.loads(message.value)
                    action = data.get("action")

                    if action == "exit":
                        logger.info("Received exit request. Stopping service.")
                        shutdown_event.set()
                        break
                    elif action == "scan_net":
                        check_lan()
                    elif action == "iot_ha_sync":
                        ha_utils.sync_ha_devices()
                    elif action == "iot_st_sync":
                        st_utils.sync_st_devices()
                    elif action == "iot_esphome_sync":
                        esphome_utils.sync_esphome_devices()
                    elif action == "iot_esphome_discover":
                        esphome_utils.discover_esphome_nodes()
                except jsonutil.JSONDecodeError:
                    logger.warning("Received non-JSON message, ignoring")
                except Exception as e:
                    logger.error(f"Error processing message: {e}")
