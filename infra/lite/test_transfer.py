import hashlib
import io
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import closed

STAMP = "20261226T122000Z"


def payload(wrong="", corrupt=False, extra=0):
    data = {name: b"\x00\r\n\xff" + name.encode() for name in closed.BACKUP_FILES[:3]}
    data["database.dump"] += bytes(extra)
    data["VERIFIED"] = (STAMP + "\n").encode()
    data["SHA256SUMS"] = "".join(
        hashlib.sha256(data[n]).hexdigest() + "  " + n + "\n"
        for n in closed.BACKUP_FILES[:3]
    ).encode()
    if corrupt:
        data["budget.tar"] = b"corrupt"
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, value in data.items():
            entry = tarfile.TarInfo(wrong if wrong and name == "budget.tar" else name)
            entry.size = len(value)
            tar.addfile(entry, io.BytesIO(value))
    return stream.getvalue()


class Transfer(unittest.TestCase):
    def test_all_record_boundaries(self):
        for blocks in range(20):
            with tempfile.TemporaryDirectory() as folder:
                closed.unpack_backup(
                    io.BytesIO(payload(extra=blocks * 512)), Path(folder), STAMP
                )

    def test_strict_archive(self):
        for bad in [
            payload("../escape"),
            payload("database.dump"),
            payload(corrupt=True),
            payload()[:4000],
            payload() + b"x",
        ]:
            with (
                tempfile.TemporaryDirectory() as folder,
                self.assertRaises((SystemExit, tarfile.TarError)),
            ):
                closed.unpack_backup(io.BytesIO(bad), Path(folder), STAMP)

    def test_retry_after_disconnect(self):
        def transfer(command, stdout, timeout):
            self.assertIn("sha256sum --quiet -c", command)
            self.assertIn("tar --format=ustar", command)
            stdout.write(payload())

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(closed, "runtime", Path(folder)),
            patch.object(closed, "get", return_value="user"),
            patch.object(closed, "run"),
            patch.object(
                closed, "remote", side_effect=subprocess.CalledProcessError(255, "ssh")
            ) as remote,
        ):
            target = Path(folder) / ("private-backup-" + STAMP)
            with self.assertRaisesRegex(SystemExit, "RetryBackup"):
                closed.backup(STAMP)
            self.assertFalse(target.exists())
            remote.side_effect = transfer
            closed.backup(STAMP)
            self.assertEqual(
                {p.name for p in target.iterdir()}, set(closed.BACKUP_FILES)
            )
            with self.assertRaises(SystemExit):
                closed.backup(STAMP)
            with self.assertRaises(SystemExit):
                closed.backup("../")
            self.assertEqual(remote.call_count, 2)
