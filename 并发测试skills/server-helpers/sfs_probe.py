#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One sandbox: optional storage metadata on create, then dump mounts / target dirs inside the sandbox.

  cd /root/agentsphere && . ./env-aio.sh \
  && export E2B_SANDBOX_URL="https://${E2B_SANDBOX_URL#https://}" \
  && /opt/e2b-env/bin/python sfs_probe.py [--mount-dir /aio] [--meta-key agentsandbox.storage.sfsturbo] \
       [--sfs-json '{"sfsTurboMounts":[...]}'] [--keep]

Without --sfs-json it is a plain create (shows what the template already mounts). ASCII only; never prints keys."""
import argparse
import asyncio
import json
import os
import time

from e2b import AsyncSandbox

PROBE = r'''
echo "### mountinfo (non-virtual fs)"; grep -vE " /(cgroup|proc|sys|dev)(/| )|cgroup|proc|sysfs|devpts|mqueue|tmpfs /(dev|sys|proc)" /proc/self/mountinfo | cut -c1-300
echo "### nfs/nfs4/fuse mounts"; grep -E "nfs|fuse|cifs|virtiofs" /proc/self/mountinfo | cut -c1-400
echo "### target dirs"; for d in __DIRS__; do if [ -e "$d" ]; then echo "--- $d"; ls -la "$d" 2>&1 | head -30; else echo "--- $d: absent"; fi; done
echo "### df"; df -hT 2>/dev/null | grep -vE "tmpfs|overlay|shm" | head -30
echo "### write test"; for d in __DIRS__; do if [ -d "$d" ]; then f="$d/.__probe_$$"; if echo probe > "$f" 2>/dev/null; then echo "$d writable: $(cat "$f")"; rm -f "$f"; else echo "$d NOT writable"; fi; fi; done
exit 0
'''


async def cmd(sb, c, timeout=30):
    r = await sb.commands.run(c, user="root", cwd="/root", timeout=timeout)
    return (r.stdout or "").rstrip()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mount-dir", default="", help="dir to inspect (repeatable; comma separated)")
    ap.add_argument("--meta-key", default="", help="metadata key for the SFS Turbo mount (e.g. agentsandbox.storage.sfsturbo)")
    ap.add_argument("--sfs-json", default="", help="JSON value for --meta-key")
    ap.add_argument("--timeout", type=int, default=600, help="sandbox TTL seconds")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--api-dump", action="store_true", help="print raw GET /sandboxes/{id} JSON (masked)")
    a = ap.parse_args()
    tpl = os.environ["TEMPLATE_ID"]
    dirs = [d for d in a.mount_dir.split(",") if d]

    metadata = {}
    if a.meta_key and a.sfs_json:
        json.loads(a.sfs_json)  # validate
        metadata[a.meta_key] = a.sfs_json
    t0 = time.perf_counter()
    try:
        sb = await AsyncSandbox.create(template=tpl, timeout=a.timeout, metadata=metadata or None)
    except Exception as e:  # noqa: BLE001
        print(f"create FAILED after {time.perf_counter() - t0:.3f}s: {type(e).__name__}: {str(e)[:500]}")
        return
    t_create = time.perf_counter() - t0
    print(f"sandbox_id={sb.sandbox_id} template={tpl} create={t_create:.3f}s metadata_keys={list(metadata)}")
    try:
        n = 0
        while True:
            n += 1
            try:
                if await cmd(sb, "echo ok", timeout=20) == "ok":
                    break
            except Exception:  # noqa: BLE001
                pass
            if time.perf_counter() - t0 > 180:
                print("sandbox never accepted commands")
                return
            await asyncio.sleep(0.2)
        print(f"echo ok after {time.perf_counter() - t0:.3f}s (attempts={n})")
        if a.api_dump:
            # raw GET /sandboxes/{id} as the platform stores it (secret-looking values masked)
            import re
            import httpx
            with httpx.Client(trust_env=False, timeout=20) as hc:      # bypass the shell's SOCKS proxy vars
                r = hc.get(f"{os.environ['E2B_API_URL'].rstrip('/')}/sandboxes/{sb.sandbox_id}",
                           headers={"X-API-Key": os.environ["E2B_API_KEY"]})
            txt = re.sub(r'("[^"]*(?:KEY|TOKEN|SECRET|PASS|PASSWORD)[^"]*"\s*:\s*)"[^"]*"', r'\1"<masked>"',
                         r.text, flags=re.I)
            print(f"raw GET /sandboxes/{{id}} http={r.status_code}:")
            print(txt[:6000])
        info = await sb.get_info()
        md = getattr(info, "metadata", None)
        print(f"sandbox metadata echoed by platform: {json.dumps(md, ensure_ascii=True)[:800] if md else md}")
        try:
            print(await cmd(sb, PROBE.replace("__DIRS__", " ".join(dirs)), timeout=25))
        except Exception as e:  # noqa: BLE001 — a hard NFS mount can block ls/df until the server answers
            print(f"probe failed: {type(e).__name__}: {str(e)[:200]}")
    finally:
        if a.keep:
            print(f"left running: {sb.sandbox_id}")
        else:
            await sb.kill()
            print(f"killed {sb.sandbox_id}")


if __name__ == "__main__":
    asyncio.run(main())
