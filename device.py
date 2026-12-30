"""Runs ON the Move (sent over SSH each time; nothing is installed there).

argv: command, sets_root, [set_id, set_name, [base_sha, new_sha] or new_name]
"""
import hashlib, json, os, sys, tarfile, time

DATA = "/data/UserData"
SCRATCH = DATA + "/Scratch"


def xattr(path, name):
    try:
        return os.getxattr(path, "user." + name).decode()
    except OSError:
        return None


def open_state():
    """The open set according to Move's settings and to Schwung."""
    index = uuid = None
    try:
        with open(DATA + "/settings/Settings.json") as f:
            index = json.load(f).get("currentSongIndex")
    except (OSError, ValueError):
        pass
    try:
        with open(DATA + "/schwung/active_set.txt") as f:
            uuid = f.readline().strip() or None
    except OSError:
        pass
    return index, uuid


def is_open(root, set_id, state):
    index, uuid = state
    own = xattr(os.path.join(root, set_id), "song-index")
    # If either side of Move's own indicator is unknown, assume open.
    if index is None or own is None:
        return True
    return str(index) == own or uuid == set_id


def reply(**kw):
    print(json.dumps(kw))
    sys.exit(0)


def main():
    cmd, root = sys.argv[1:3]
    if cmd == "list":
        state, sets = open_state(), []
        for set_id in sorted(os.listdir(root)):
            d = os.path.join(root, set_id)
            if not os.path.isdir(d):
                continue
            for name in os.listdir(d):
                p = os.path.join(d, name, "Song.abl")
                if os.path.isfile(p):
                    st = os.stat(p)
                    sets.append(dict(id=set_id, name=name, size=st.st_size, mtime=st.st_mtime,
                                     index=xattr(d, "song-index"), cloud=xattr(d, "local-cloud-state"), color=xattr(d, "song-color"),
                                     open=is_open(root, set_id, state)))
        reply(sets=sets)

    set_id, name = sys.argv[3:5]
    folder = os.path.join(root, set_id, name)
    path = os.path.join(folder, "Song.abl")
    if cmd == "read":
        with open(path, "rb") as f:
            sys.stdout.buffer.write(f.read())
        return
    if cmd == "pack":
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as t:
            t.add(folder, arcname=name)
        return

    if cmd == "rename":
        # A set's name is its folder's. Move looks the folder up each time it saves or shows the name.
        new, base = sys.argv[5], os.path.join(root, set_id)
        if os.path.lexists(os.path.join(base, new)):
            reply(error="It has that name already.")
        os.rename(folder, os.path.join(base, new))
        time.sleep(0.5)
        if os.listdir(base) != [new]:
            reply(error="The Move was saving this set just now, and there may be a second folder in it: " + base)
        reply(ok=True)

    if cmd == "save":
        base_sha, new_sha = sys.argv[5:7]
        data = sys.stdin.buffer.read()
        if hashlib.sha256(data).hexdigest() != new_sha:
            reply(error="The transfer to the Move was incomplete. Nothing was saved.")
        if is_open(root, set_id, open_state()):
            reply(error="This set is open on the Move. Open a different set there, then save again.", code="open")
        st = os.stat(path)
        tmp = os.path.join(SCRATCH, "move-browser-editor-%d.tmp" % os.getpid())
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, st.st_mode & 0o777)
            # Checked last, so the window before the swap is as small as possible.
            with open(path, "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() != base_sha:
                    reply(error="This set changed on the Move since you loaded it. Reload it before saving.", code="changed")
            if is_open(root, set_id, open_state()):
                reply(error="This set was just opened on the Move. Nothing was saved.", code="open")
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        fd = os.open(folder, os.O_RDONLY)
        os.fsync(fd)
        os.close(fd)
        try:
            os.setxattr(os.path.join(root, set_id), "user.last-modified-time",
                        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()).encode())
        except OSError:
            pass
        reply(ok=True)


if __name__ == "__main__":
    main()
