"""Transport check only: replace this command with your harness."""

import json
import sys

event = json.loads(sys.stdin.buffer.readline().decode("utf-8"))
sys.stdout.buffer.write(("[echo] " + event["text"] + "\n").encode("utf-8"))
