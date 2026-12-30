# Modified for containerization: logging to stdout instead of file
"""Main application for the ALFR3D user service, handling user management and state tracking."""

# Standard library imports
import os
import sys
import time
import logging
import threading
from datetime import datetime, timedelta, timezone

shutdown_event = threading.Event()

# Third-party imports
from common import jsonutil  # noqa: E402
import pymysql  # Changed from MySQLdb to pymysql  # noqa: E402
from kafka import KafkaConsumer  # noqa: E402
from kafka.errors import KafkaError  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../common"))
from common import get_producer, get_kafka_url, db_utils  # noqa: E402
from common import heartbeat  # noqa: E402
from common.day_context import get_day_context  # noqa: E402

# current path from which python is executed
CURRENT_PATH = os.path.dirname(__file__)

# Heartbeat file the Kafka consumer touches on every connect attempt and poll cycle.
# A stale heartbeat means the consumer is wedged (typically blocked in a connect at
# boot, racing the broker) even though the process itself is still alive -- the
# container HEALTHCHECK keys off this file. See common/heartbeat.py.
HEARTBEAT_PATH = "/tmp/user_heartbeat"

# set up logging
logger = logging.getLogger("UsersLog")
log_level = os.environ.get("LOG_LEVEL", "INFO").upper()
logger.setLevel(getattr(logging, log_level))
formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
# Changed to stream handler for container logging
handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(formatter)
logger.addHandler(handler)

MYSQL_DATABASE = os.environ["MYSQL_DATABASE"]
MYSQL_USER = os.environ["MYSQL_USER"]
MYSQL_PSWD = os.environ["MYSQL_PSWD"]
MYSQL_DB = os.environ["MYSQL_NAME"]
ALFR3D_ENV_NAME = os.environ["ALFR3D_ENV_NAME"]

# A guest offline for at least this long before coming back online is treated as starting a
# fresh stay (continuous_stay_since resets) rather than continuing their current one -- reuses
# speak_welcome()'s own existing "It's been a while" tier (time_away_hours >= 24) as the
# same-stay/new-stay boundary, so a day trip doesn't reset the clock but an overnight-or-longer
# absence does. See continuous-stay guest decay
# (common.spotify_utils.guest_stay_energy_contribution).
CONTINUOUS_STAY_RESET_GAP_HOURS = 24

producer = None
while producer is None:
    try:
        kafka_url = get_kafka_url()
        print("Connecting to Kafka at: " + kafka_url)
        producer = get_producer()
        logger.info("Connected to Kafka")
    except Exception:
        logger.error("Failed to connect to Kafka, retrying in 5 seconds")
        time.sleep(5)


def check_mute() -> bool:
    """
    Description:
             checks what time it is and decides if Alfr3d should be quiet
             - between wake-up time and bedtime
             - only when Athos is at home
             - only when 'owner' is at home
    """
    return db_utils.check_mute_optimized(ALFR3D_ENV_NAME)


def send_event(event_type, message):
    """Send event to event-stream topic"""
    if producer:
        event = {
            "id": f"user_{event_type}_{datetime.now(timezone.utc).isoformat()}",
            "type": event_type,
            "message": message,
            "time": datetime.now(timezone.utc).isoformat(),
        }
        try:
            producer.send("event-stream", jsonutil.dumps(event))
            producer.flush()
            logger.info(f"Sent event: {event}")
        except KafkaError as e:
            logger.error(f"Kafka error sending event: {e}")
        except Exception as e:
            logger.error(f"Failed to send event: {e}")


class User:
    """
    User Class for Alfr3d Users
    """

    name = "unknown"
    state = "offline"
    last_online = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    userType = "guest"

    def create(self):
        logger.info("Creating a new user")
        db = pymysql.connect(
            host=MYSQL_DATABASE, user=MYSQL_USER, password=MYSQL_PSWD, database=MYSQL_DB
        )
        cursor = db.cursor()

        try:
            exists = self.get()
        except Exception:
            exists = False
        if exists:
            logger.error("User with that name already exists")
            db.close()
            return False

        logger.info("Creating a new DB entry for user: " + self.name)
        if self.last_online is None:
            self.last_online = datetime(1970, 1, 1)

        try:
            cursor.execute(
                """
                SELECT s.id as state_id, ut.id as type_id, e.id as env_id
                FROM states s
                JOIN user_types ut ON 1=1
                JOIN environment e ON 1=1
                WHERE s.state = 'offline' AND ut.type = 'guest' AND e.name = %s
                """,
                (ALFR3D_ENV_NAME,),
            )
            result = cursor.fetchone()
            if not result:
                logger.error("Failed to get lookup IDs")
                db.rollback()
                db.close()
                return False

            usrstate, usrtype, envid = result

            cursor.execute(
                "INSERT INTO user(username, last_online, created_at, state, type, environment_id) "
                "VALUES (%s, %s, NOW(), %s, %s, %s)",
                (self.name, self.last_online, usrstate, usrtype, envid),
            )
            db.commit()
        except Exception as e:
            logger.error("Failed to create a new entry in the database")
            logger.error("Traceback: " + str(e))
            db.rollback()
            db.close()
            return False

        db.close()
        if not check_mute():
            producer.send("speak", b"A new user has been added to the database")
        else:
            send_event("info", "Speak request muted: A new user has been added to the database")
        event = {
            "id": f"user_created_{self.name}_{datetime.now().strftime('%Y%m%d%H%M%S')}",
            "type": "success",
            "message": f"New user {self.name} created",
            "time": datetime.now(timezone.utc).isoformat(),
        }
        producer.send("event-stream", jsonutil.dumps(event))
        return True

    def get(self):
        """
        Description:
            Find a user from DB by name
        """
        logger.info("Looking for user: " + self.name)
        db = pymysql.connect(
            host=MYSQL_DATABASE, user=MYSQL_USER, password=MYSQL_PSWD, database=MYSQL_DB
        )
        cursor = db.cursor()
        # Explicit column list: the rows below are read positionally, so a bare
        # SELECT * breaks whenever a migration adds a column (0038 added
        # user.title AFTER about_me and shifted state/last_online/type). Keep
        # this column order in sync with the indices used below.
        cursor.execute(
            "SELECT id, username, email, password_hash, about_me, state, "
            "last_online, environment_id, type, created_at FROM user WHERE username = %s",
            (self.name,),
        )
        data = cursor.fetchone()

        if not data:
            logger.warning("Failed to find user with username: " + self.name + " in the database")
            db.close()
            return False

        # print data
        self.name = data[1]
        self.state = data[5]
        self.last_online = data[6]
        self.userType = data[8]

        db.close()
        return True

    def update(self):
        """
        Description:
            Update a User in DB
        """
        logger.info("Updating user: " + self.name)
        db = pymysql.connect(
            host=MYSQL_DATABASE, user=MYSQL_USER, password=MYSQL_PSWD, database=MYSQL_DB
        )
        cursor = db.cursor()
        cursor.execute("SELECT * from user WHERE username = %s", (self.name,))
        data = cursor.fetchone()

        if not data:
            logger.warning("Failed to find user with username: " + self.name + " in the database")
            db.close()
            return False

        logger.info("User found")
        logger.debug(data)

        try:
            cursor.execute(
                "UPDATE user SET username = %s WHERE username = %s",
                (self.name, self.name),
            )
            cursor.execute(
                "UPDATE user SET last_online = %s WHERE username = %s",
                (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), self.name),
            )
            cursor.execute("SELECT * from states WHERE state = %s", ("online",))
            data = cursor.fetchone()
            if not data:
                logger.error("Online state not found")
                db.rollback()
                db.close()
                return False

            cursor.execute("SELECT * from environment WHERE name = %s", (ALFR3D_ENV_NAME,))
            data = cursor.fetchone()
            if not data:
                logger.error("Environment not found")
                db.rollback()
                db.close()
                return False
            envid = data[0]
            cursor.execute(
                "UPDATE user SET environment_id = %s WHERE username = %s",
                (envid, self.name),
            )

            db.commit()
        except Exception as e:
            logger.error("Failed to update the database")
            logger.error("Traceback: " + str(e))
            db.rollback()
            db.close()
            return False

        db.close()
        logger.info("Updated user: " + self.name)
        return True

    def delete(self):
        """
        Description:
            Delete a User from DB
        """
        logger.info("Deleting a User")
        db = pymysql.connect(
            host=MYSQL_DATABASE, user=MYSQL_USER, password=MYSQL_PSWD, database=MYSQL_DB
        )
        cursor = db.cursor()
        cursor.execute("SELECT * from user WHERE username = %s", (self.name,))
        data = cursor.fetchone()

        if not data:
            logger.warning("Failed to find user with username: " + self.name + " in the database")
            db.close()
            return False

        logger.info("User found")

        try:
            cursor.execute("DELETE from user WHERE username = %s", (self.name,))
            db.commit()
        except Exception as e:
            logger.error("Failed to update the database")
            logger.error("Traceback: " + str(e))
            db.rollback()
            db.close()
            return False

        db.close()
        logger.info("Deleted user with username: " + self.name)
        return True


def refresh_user_devices(user, cursor, db, env_id):
    """
    Updates the user's last_online timestamp based on the most recent device activity.
    """
    logger.info("Refreshing user devices for " + user[1])
    last_online = user[6]
    if user[6] is None:
        last_online = datetime(1970, 1, 1)

    try:
        logger.info("Fetching user devices")
        cursor.execute(
            "SELECT d.last_online FROM device d "
            "INNER JOIN device_types dt ON d.device_type = dt.id "
            "WHERE user_id = %s AND (type = 'guest' OR type = 'resident')",
            (user[0],),
        )
        devices = cursor.fetchall()
        for device in devices:
            if device[0] and (device[0] > last_online):
                logger.info("Updating user " + user[1])
                cursor.execute(
                    "UPDATE user SET last_online = %s, environment_id = %s WHERE username = %s",
                    (str(device[0]), str(env_id), user[1]),
                )
                db.commit()
                last_online = device[0]
    except Exception as e:
        logger.error("Failed to update the database")
        logger.error("Traceback: " + str(e))
        db.rollback()
        raise  # Re-raise to handle in caller

    return last_online


def update_user_state(user, cursor, db, stat, producer, last_online):
    """
    Updates the user's state to online or offline based on last_online timestamp.
    Sends Kafka events for state changes.
    """
    try:
        time_now = datetime.now(timezone.utc)
        if last_online:
            delta = time_now - last_online.replace(tzinfo=timezone.utc)
        else:
            delta = timedelta(minutes=60)
    except Exception:
        logger.error("Failed to figure out the timedelta")
        delta = timedelta(minutes=60)

    if delta < timedelta(minutes=30):  # 30 minutes
        logger.info("User is online")
        if user[5] == stat["offline"]:
            # alfr3d itself has a user row for device/system attribution (see
            # user_types id 5) but shouldn't announce its own presence like a
            # household member — suppress just the TTS greetings, not the
            # state tracking below.
            is_alfr3d_self = user[1] == "alfr3d"
            if not is_alfr3d_self:
                logger.info(user[1] + " just came online")
                if not check_mute():
                    producer.send("speak", bytes(user[1] + " just came online", "utf-8"))
                else:
                    send_event("info", f"Speak request muted: {user[1]} just came online")
            cursor.execute(
                "UPDATE user SET state = %s WHERE username = %s",
                (stat["online"], user[1]),
            )
            logger.info(f"User {user[1]} state changed to online")
            cursor.execute("SELECT * FROM user_types where id = %s", (user[8],))
            usr_type = cursor.fetchone()
            if not usr_type:
                logger.error("User type not found")
                return
            if usr_type[1].lower() == "guest":
                # Continuous-stay guest decay: figure out whether this is the same stay
                # continuing (short gap, e.g. a day trip) or a fresh one starting (a real
                # departure) using the same pre-update last_online (user[6]) speak_welcome()
                # uses for its own "how long were they gone" tiering.
                try:
                    prior_last_online = user[6]
                    if prior_last_online:
                        tz = prior_last_online.tzinfo
                        prior_last_online_aware = (
                            prior_last_online.replace(tzinfo=timezone.utc)
                            if tz is None
                            else prior_last_online
                        )
                        hours_away = (time_now - prior_last_online_aware).total_seconds() / 3600
                    else:
                        hours_away = CONTINUOUS_STAY_RESET_GAP_HOURS
                except Exception:
                    hours_away = CONTINUOUS_STAY_RESET_GAP_HOURS

                if hours_away >= CONTINUOUS_STAY_RESET_GAP_HOURS:
                    cursor.execute(
                        "UPDATE user SET continuous_stay_since = %s WHERE username = %s",
                        (time_now, user[1]),
                    )
                else:
                    cursor.execute(
                        "UPDATE user SET continuous_stay_since = "
                        "COALESCE(continuous_stay_since, %s) WHERE username = %s",
                        (time_now, user[1]),
                    )
            if not is_alfr3d_self:
                speak_welcome(producer, user[1], usr_type[1], user[6])
            event = {
                "id": f"user_online_{user[1]}_{datetime.now().strftime('%Y%m%d%H%M%S')}",
                "type": "info",
                "message": f"User {user[1]} came online",
                "time": datetime.now(timezone.utc).isoformat(),
                "subject_type": "user",
                "subject_id": str(user[0]),
                "verb": "came_online",
            }
            producer.send("event-stream", jsonutil.dumps(event))
    else:
        logger.info("User is offline")
        if user[5] == stat["online"]:
            logger.info(user[1] + " went offline")
            cursor.execute(
                "UPDATE user SET state = %s WHERE username = %s",
                (stat["offline"], user[1]),
            )
            logger.info(f"User {user[1]} state changed to offline")
            cursor.execute(
                "UPDATE device SET state = %s WHERE user_id = %s",
                (stat["offline"], user[0]),
            )
            event = {
                "id": f"user_offline_{user[1]}_{datetime.now().strftime('%Y%m%d%H%M%S')}",
                "type": "warning",
                "message": f"User {user[1]} went offline",
                "time": datetime.now(timezone.utc).isoformat(),
                "subject_type": "user",
                "subject_id": str(user[0]),
                "verb": "went_offline",
            }
            producer.send("event-stream", jsonutil.dumps(event))

    try:
        db.commit()
    except Exception:
        logger.error("Failed to update the database")
        db.rollback()
        db.close()
        raise


def speak_welcome(producer, user_name, user_type, last_online):
    """
    Speaks a welcome message to a user who just came online.
    Greeting varies by user type and time since last seen.
    """
    try:
        time_now = datetime.now(timezone.utc)
        if last_online:
            tz = last_online.tzinfo
            last_online_aware = (
                last_online.replace(tzinfo=timezone.utc) if tz is None else last_online
            )
            time_away = time_now - last_online_aware
        else:
            time_away = timedelta(days=365)
    except Exception:
        time_away = timedelta(days=1)

    time_away_hours = time_away.total_seconds() / 3600

    user_type_lower = user_type.lower() if user_type else "guest"

    if user_type_lower == "owner":
        base_greeting = f"Welcome home, {user_name}"
    elif user_type_lower == "resident":
        base_greeting = f"Hello {user_name}, welcome back"
    elif user_type_lower == "guest":
        base_greeting = f"Welcome {user_name}"
    else:
        base_greeting = f"Hello {user_name}"

    if time_away_hours >= 168:
        time_suffix = "Long time no see"
    elif time_away_hours >= 24:
        time_suffix = "It's been a while"
    elif time_away_hours >= 1:
        time_suffix = "Good to see you"
    else:
        time_suffix = None

    if time_suffix:
        full_greeting = f"{base_greeting}. {time_suffix}"
    else:
        full_greeting = base_greeting

    # Lead with a time-of-day greeting when it's daytime; day_context returns an
    # empty greeting overnight, so late arrivals just get "Welcome home, ...".
    try:
        tod_greeting = get_day_context(ALFR3D_ENV_NAME).greeting
        if tod_greeting:
            full_greeting = f"{tod_greeting}. {full_greeting}"
    except Exception as e:
        logger.warning(f"speak_welcome: day context unavailable ({e})")

    if not check_mute():
        producer.send("speak", full_greeting.encode("utf-8"))
    else:
        send_event("info", f"Speak request muted: {full_greeting}")


# refreshes state and last_online for all users
def refresh_all():
    """
    Refreshes the state and last_online timestamp for all users based on device activity.
    For each user, updates last_online to the most recent device last_online if newer,
    then sets the user state to online if last_online is within 30 minutes, otherwise offline.
    Sends Kafka events for state changes and updates associated devices when going offline.
    """
    logger.info("Refreshing users")

    db = pymysql.connect(
        host=MYSQL_DATABASE, user=MYSQL_USER, password=MYSQL_PSWD, database=MYSQL_DB
    )
    cursor = db.cursor()
    # Explicit column list: rows are read positionally by refresh_user_devices()
    # and update_user_state() (user[5]=state, user[6]=last_online, user[8]=type),
    # so a bare SELECT * breaks whenever a migration adds a column (0038 added
    # user.title AFTER about_me). Keep this order in sync with those indices.
    cursor.execute(
        "SELECT id, username, email, password_hash, about_me, state, "
        "last_online, environment_id, type, created_at FROM user"
    )
    user_data = cursor.fetchall()

    # figure out device types
    dev_types = {}
    cursor.execute("SELECT * FROM device_types;")
    types = cursor.fetchall()
    for type in types:
        dev_types[type[1]] = type[0]

    # figure out states
    stat = {}
    cursor.execute("SELECT * FROM states;")
    states = cursor.fetchall()
    for state in states:
        stat[state[1]] = state[0]

    # figure out environments
    env_id = None
    cursor.execute("SELECT * FROM environment WHERE name = %s", (ALFR3D_ENV_NAME,))
    env_data = cursor.fetchone()
    if env_data:
        env_id = env_data[0]

    for user in user_data:
        logger.info("Refreshing user " + user[1])
        logger.debug(user)

        try:
            last_online = refresh_user_devices(user, cursor, db, env_id)
            update_user_state(user, cursor, db, stat, producer, last_online)
        except Exception:
            continue

    db.close()
    logger.info("Refreshed all users")
    return True


def connect_consumer():
    """Joins the "user" topic as a named group, so Kafka remembers how far this service has read.

    Without a group every restart reread the whole topic: thousands of refreshes, and any old
    "create" or "delete" carried out again. A message sent while the service is down is still
    delivered when it comes back. "latest" only decides where a group with no saved position starts.
    """
    return KafkaConsumer(
        "user",
        bootstrap_servers=get_kafka_url(),
        group_id="user-service",
        auto_offset_reset="latest",
        enable_auto_commit=False,
    )


def handle_messages(messages):
    """Carries out one poll's messages in order. A refresh recomputes everybody from the current
    data, so any number of them in one batch is one refresh, done last. Returns False on exit."""
    refresh = False
    keep_running = True
    for message in messages:
        if message.value is None:
            continue
        value = message.value.decode("utf-8", "replace")
        if value == "alfr3d-user.exit":
            logger.info("Received exit request. Stopping service.")
            keep_running = False
            break
        if value == "refresh-all":
            refresh = True
        key = message.key.decode("utf-8", "replace") if message.key else None
        if key in ("create", "delete"):
            usr = User()
            usr.name = value
            if key == "create":
                usr.create()
            else:
                usr.delete()
    if refresh:
        refresh_all()
    return keep_running


def run_once(consumer):
    """One poll. The position is saved only after the work is done, so a crash repeats the batch
    rather than losing it. Returns False when asked to exit."""
    messages = [m for batch in consumer.poll(timeout_ms=1000).values() for m in batch]
    if not messages:
        return True
    keep_running = handle_messages(messages)
    try:
        consumer.commit()
    except KafkaError as e:
        logger.warning(f"Could not save the position in the user topic: {e}")
    return keep_running


if __name__ == "__main__":
    # get all instructions from Kafka
    logger.info("Starting Alfr3d's user service")
    heartbeat.start_watchdog(HEARTBEAT_PATH, log=logger)
    if not db_utils.wait_for_db():
        logger.error("Exiting: could not connect to MySQL")
        sys.exit(1)
    consumer = None
    retry_count = 0
    while consumer is None and not shutdown_event.is_set():
        heartbeat.touch(HEARTBEAT_PATH)
        try:
            consumer = connect_consumer()
            logger.info("Connected to Kafka user topic")
        except Exception:
            retry_count += 1
            wait_time = min(5 * (2 ** (retry_count - 1)), 60)
            logger.error(f"Failed to connect to Kafka user topic, retrying in {wait_time} seconds")
            shutdown_event.wait(wait_time)

    if shutdown_event.is_set():
        logger.info("Shutdown requested during connection attempt")
        sys.exit(0)

    while not shutdown_event.is_set():
        heartbeat.touch(HEARTBEAT_PATH)
        if not run_once(consumer):
            shutdown_event.set()
    consumer.close(autocommit=False)
