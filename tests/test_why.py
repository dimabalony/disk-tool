"""Whole-disk history, including the older lines that only list changes."""
import json
import os
import plistlib
import subprocess
from unittest.mock import patch

from helpers import HomeTestCase


class History(HomeTestCase):
    def test_same_container(self):
        t = self.tool
        volumes = [{"DeviceIdentifier": "disk1s1", "Roles": ["Data"], "CapacityInUse": 30},
                   {"DeviceIdentifier": "disk1s2", "Roles": ["VM"], "CapacityInUse": 5},
                   {"DeviceIdentifier": "disk1s3", "Roles": [], "CapacityInUse": 3}]
        data = {"Containers": [{"Volumes": [dict(volumes[1], DeviceIdentifier="disk2s1")]},
                               {"Volumes": volumes}]}
        with patch.object(subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, "header\n/dev/disk1s1 1 2 3 4 /data"),
                subprocess.CompletedProcess([], 0, plistlib.dumps(data))]) as run:
            disk = t.disk_numbers(self.home, 20, 0)
        self.assertEqual(run.call_args.args[0], ["diskutil", "apfs", "list", "-plist"])
        self.assertEqual(disk["data_volume_used"], 30)
        self.assertEqual(disk["volumes"], {"VM": 5, "Other": 3})

    def test_every_box(self):
        t = self.tool
        def item(kind, name):
            return dict(kind=kind, id=kind, rel=name, bytes=20, on_disk=10)
        scan = dict(disk=dict(total=100, free=50, volumes={"Recovery": 7}),
                    items=[item("cache", "a"), item("cache", "b"), item("unknown", "work"),
                           item("private", "work/client"), item("cache", "work/client/secret")],
                    private=["work/client"], outside=dict(local_snapshots=2,
                    locations=[dict(path="/opt", bytes=15)]))
        self.assertEqual(t._boxes(scan), {"catalog:cache": 20, "~/work": 10,
                         "private:~/work/client": 10, "/opt": 15, "volume:Recovery": 7,
                         "snapshots": 2, "rest": -12})

    def test_watch_and_scrub(self):
        self.write("work/client/secret/file")
        self.run_tool("private", "add", "work/client")
        self.run_tool("watch", "--no-notify")
        entry = self.tool.read_change_log(self.home)[0]
        self.assertNotIn("secret", json.dumps(entry))
        self.assertGreater(entry["boxes"]["private:~/work/client"], 0)
        self.run_tool("private", "add", "work")
        self.assertNotIn("client", json.dumps(self.tool.read_change_log(self.home)))
