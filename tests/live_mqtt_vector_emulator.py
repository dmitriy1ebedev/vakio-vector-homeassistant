import json,time
from pathlib import Path
import paho.mqtt.client as mqtt
root=Path("/config")
wire=root/"wire.jsonl"
down="server/lab_vector/vector/mode"
up="device/lab_vector/vector/mode"
def log(**event):
    with wire.open("a") as f:
        f.write(json.dumps(dict(t=time.monotonic(), **event))+"\n")
def connect(c,u,flags,rc,properties):
    if rc.is_failure: raise RuntimeError(rc)
    c.subscribe(down, qos=0)
def subscribed(c,u,mid,reasons,properties):
    if any(rc.is_failure for rc in reasons): raise RuntimeError(reasons)
    log(stage="suback")
    (root/"EMULATOR_READY").touch()
def message(c,u,msg):
    p=json.loads(msg.payload)
    log(stage="receive", payload=p)
    speed=p["capabilities"].get("speed",3)
    c.publish(up, json.dumps({"capabilities":{"on_off":"on","mode":"manual","speed":speed,"stepper":1}}), qos=0)
    log(stage="reply", speed=speed)
c=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="wire-emulator", protocol=mqtt.MQTTv5)
c.on_connect=connect
c.on_subscribe=subscribed
c.on_message=message
end=time.monotonic()+150
while True:
    try:
        c.connect("127.0.0.1",18883,keepalive=20)
        break
    except ConnectionRefusedError:
        if time.monotonic()>end: raise
        time.sleep(.1)
while time.monotonic()<end:
    if c.loop(timeout=.2)!=0: raise RuntimeError("emulator disconnected")
