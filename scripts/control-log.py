"""Copy home control changes into a permanent SQLite DB (outside recorder purge).

Runs inside the HA container, reads the HA DB read-only, writes only
/config/control-logs/control.db:
  docker exec -i homeassistant python3 - < control-log.py
Table control_log(ts, entity_id, name, old, new, cause, state_id unique).
Example: sqlite3 control.db "select * from control_log where entity_id like 'climate.%' order by ts desc limit 20"
cause: automation/script name, "사용자 <name> (HA)" or "외부 (월패드·앱·클라우드)".
Tracked: climate (mode, setpoint), fan (on/off, mode, speed), switch, light, number (living dimmer),
input_boolean, LG purifier selects. Polling noise (same tracked values) is skipped.
"""
import json
import sqlite3
from datetime import datetime

out = sqlite3.connect("/config/control-logs/control.db")
out.executescript("""
create table if not exists control_log (
  id integer primary key, ts text not null, entity_id text not null, name text,
  old text, new text, cause text, state_id integer unique);
create index if not exists control_log_ts on control_log(ts);
create index if not exists control_log_entity on control_log(entity_id, ts);
""")
last = out.execute("select coalesce(max(state_id), 0) from control_log").fetchone()[0]
db = sqlite3.connect("file:/config/home-assistant_v2.db?mode=ro", uri=True)

PREFIX = ("climate.", "fan.", "switch.", "light.", "number.geosil_geosildeung_balggi", "input_boolean.", "select.cimsil_gonggiceongjeonggi_")
KEYS = {"climate": ("temperature",), "fan": ("preset_mode", "percentage")}

users = {}
try:
    for u in json.load(open("/config/.storage/auth"))["data"]["users"]:
        users[u["id"]] = u.get("name") or "?"
except Exception:
    pass

# context id -> cause, from automation/script runs and service calls
cause = {}
for etype, data, ctx, uid in db.execute(
    """select t.event_type, d.shared_data, e.context_id_bin, e.context_user_id_bin
       from events e join event_types t on t.event_type_id = e.event_type_id
       left join event_data d on d.data_id = e.data_id
       where t.event_type in ('automation_triggered', 'script_started', 'call_service')"""
):
    d = json.loads(data or "{}")
    if etype == "automation_triggered":
        cause[ctx] = "자동화: " + str(d.get("name"))
    elif etype == "script_started":
        cause.setdefault(ctx, "스크립트: " + str(d.get("name")))
    elif uid:
        cause.setdefault(ctx, "사용자 %s (HA)" % users.get(uid.hex(), uid.hex()[:8]))


def view(entity, state, attrs):
    dom = entity.split(".")[0]
    parts = [state]
    for k in KEYS.get(dom, ()):
        if attrs.get(k) is not None:
            parts.append("%s=%s" % (k, attrs[k]))
    return " ".join(parts)


prev = {}
# seed previous values from the row just before the window
rows = db.execute(
    """select s.state_id, m.entity_id, s.state, a.shared_attrs, s.last_updated_ts,
              s.context_id_bin, s.context_user_id_bin, s.context_parent_id_bin
       from states s join states_meta m on m.metadata_id = s.metadata_id
       left join state_attributes a on a.attributes_id = s.attributes_id
       order by s.state_id"""
)
new_rows = []
for sid, ent, st, attrs, ts, ctx, uid, pctx in rows:
    if not ent.startswith(PREFIX) or st in (None, "unavailable", "unknown"):
        continue
    a = json.loads(attrs or "{}")
    v = view(ent, st, a)
    old = prev.get(ent)
    prev[ent] = v
    if sid <= last or old is None or old == v:
        continue
    why = cause.get(ctx) or cause.get(pctx)
    if not why and uid:
        why = "사용자 %s (HA)" % users.get(uid.hex(), uid.hex()[:8])
    new_rows.append((datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"), ent,
                     a.get("friendly_name", ""), old, v, why or "외부 (월패드·앱·클라우드)", sid))
with out:
    out.executemany("insert or ignore into control_log(ts, entity_id, name, old, new, cause, state_id)"
                    " values (?, ?, ?, ?, ?, ?, ?)", new_rows)
print("control-log: +%d rows, total %d" % (len(new_rows), out.execute("select count(*) from control_log").fetchone()[0]))
