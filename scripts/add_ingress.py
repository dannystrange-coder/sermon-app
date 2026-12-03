"""Back up the cloudflared config and add a hostname (default sermon.dannystrange.com) above the catch-all rule.
Usage: python3 add_ingress.py CONFIG_PATH PORT [HOSTNAME]"""
import shutil, sys, time
HOST = sys.argv[3] if len(sys.argv) > 3 else "sermon.dannystrange.com"
path, port = sys.argv[1], sys.argv[2]
lines = open(path).read().splitlines(True)
if any(HOST in l for l in lines):
    print("Rule for %s already present; no change." % HOST); sys.exit(0)
start = next((i for i, l in enumerate(lines) if l.strip() == "ingress:"), None)
if start is None:
    sys.exit("No 'ingress:' section found in %s" % path)
catch = None
for i in range(start + 1, len(lines)):
    s = lines[i].strip()
    if s.startswith("- ") and "service:" in s and "hostname" not in s:
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if "hostname" not in nxt:
            catch = i; break
if catch is None:
    sys.exit("No catch-all rule (like '- service: http_status:404') found")
ind = lines[catch][: len(lines[catch]) - len(lines[catch].lstrip())]
backup = "%s.bak-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
shutil.copy2(path, backup)
lines[catch:catch] = ["%s- hostname: %s\n" % (ind, HOST), "%s  service: http://localhost:%s\n" % (ind, port)]
open(path, "w").write("".join(lines))
print("Backup: %s" % backup)
print("Added %s -> http://localhost:%s" % (HOST, port))
