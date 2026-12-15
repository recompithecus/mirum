"""A player's named pad holds that player only while it is connected (host/pad_sdl.c, assign_players).

A player can be given a pad by name (the Controls page's Controller row, kept as player_pad<N>=<name>). A name used to
hold its player with no pad of that name connected: with player_pad1 naming a pad that was gone, or one SDL names
another way ("Razer Razer Kishi V2" saved, "Razer Kishi V2" connected), the only controller became player 2 and nobody
was player 1. Wonder reads player 1 alone in single player, so no input reached the game.

Production's hos_sdl_player_pad, hos_sdl_player_wanted and assign_players are compiled over stand-in pads (a pad is its
name; no device is read), connected and taken away as pads_poll does it, then checked:

- with no names, pads take the lowest free players in the order they connected, and keep their number while open;
- a named pad that is connected is its player, whichever pad connected first, and the others take the players left;
- a name with no pad of that name connected leaves its player to a pad nobody named;
- the name stays, and its pad is that player again when it connects.

python -I -B tests/test_player_pad_names.py [--cc gcc]
"""
import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))   # (python -I leaves the check's own folder off the path)
from srccut import block   # noqa: E402
from compiler_command import compiler_command, parse_compiler  # noqa: E402

RUN_ALL_ARGS = ["--cc", "{cc}"]

ROOT = Path(__file__).resolve().parents[1]

PRELUDE = r"""#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static const char *what;   /* (the case being checked, for the message) */
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "FAIL: %s: %s\n", what, #x); exit(1); } } while (0)
typedef int SRWLOCK;
#define SRWLOCK_INIT 0
static void AcquireSRWLockShared(SRWLOCK *p) { (void)p; }
static void ReleaseSRWLockShared(SRWLOCK *p) { (void)p; }
static void AcquireSRWLockExclusive(SRWLOCK *p) { (void)p; }
static void ReleaseSRWLockExclusive(SRWLOCK *p) { (void)p; }
static void hos_log(const char *fmt, ...) { (void)fmt; }
static const char *hos_sdl_pad_name(void *gc) { return gc; }   /* (a stand-in pad is its name) */
"""

# (what assign_players reads of a pad, of production's pads[])
PADS = r"""
static struct { void *gc; int motion_only; uint32_t serial; int8_t player; } pads[MAX_PADS];
static uint32_t pads_opened;
"""

MAIN = r"""
/* a controller connects, as pads_poll opens it: the first free slot, the next serial, its player given after */
static int plug(const char *name) {
    int slot = 0;
    while (pads[slot].gc) slot++;
    pads[slot].gc = (void *)name, pads[slot].serial = ++pads_opened;
    pads[slot].motion_only = 0, pads[slot].player = -1;
    assign_players();
    return slot;
}
/* and one goes away */
static void unplug(int slot) {
    pads[slot].gc = NULL, pads[slot].player = -1;
    assign_players();
}
/* the game started again: nothing connected, the names as the options file gives them */
static void start(const char *p1, const char *p2) {
    memset(pads, 0, sizeof pads);
    for (int k = 0; k < MAX_PADS; k++) pads[k].player = -1;
    for (int p = 0; p < 4; p++) hos_sdl_player_pad(p, p == 0 ? p1 : p == 1 ? p2 : "");
}

int main(void) {
    char nm[128];
    int a, b;

    /* No names: the lowest free players in the order they connected; a pad keeps its number while it is open */
    what = "no names";
    start("", "");
    a = plug("Pad A"), b = plug("Pad B");
    CHECK(pads[a].player == 0 && pads[b].player == 1);
    unplug(a);
    CHECK(pads[b].player == 1);
    a = plug("Pad A");
    CHECK(pads[a].player == 0 && pads[b].player == 1);

    /* A named pad that is connected is its player, whichever connected first; the other takes the lowest left */
    what = "a named pad that is connected";
    start("Pad B", "");
    b = plug("Pad B"), a = plug("Pad A");
    CHECK(pads[b].player == 0 && pads[a].player == 1);
    unplug(b);   /* (it went away: the other is open, and keeps its number, as with no names) */
    CHECK(pads[a].player == 1);
    start("Pad B", "");
    a = plug("Pad A"), b = plug("Pad B");
    CHECK(pads[b].player == 0 && pads[a].player == 1);
    start("", "Pad A");
    a = plug("Pad A"), b = plug("Pad B");
    CHECK(pads[a].player == 1 && pads[b].player == 0);

    /* The report: player 1's name is a pad that is not connected (SDL names it another way). The one controller there
       is player 1, at every poll */
    what = "player 1's named pad is not connected";
    start("Razer Razer Kishi V2", "");
    a = plug("Razer Kishi V2");
    CHECK(pads[a].player == 0);
    assign_players();
    CHECK(pads[a].player == 0);

    /* The name stays (the menu writes it back to the options file), and its pad is player 1 again when it connects:
       the pad that had the player takes the lowest left */
    what = "the named pad connects later";
    CHECK(hos_sdl_player_wanted(0, nm, sizeof nm) && !strcmp(nm, "Razer Razer Kishi V2"));
    b = plug("Razer Razer Kishi V2");
    CHECK(pads[b].player == 0 && pads[a].player == 1);

    /* Two names, neither pad connected: two controllers are players 1 and 2, not 3 and 4 */
    what = "two names, neither pad connected";
    start("Gone 1", "Gone 2");
    a = plug("Pad A"), b = plug("Pad B");
    CHECK(pads[a].player == 0 && pads[b].player == 1);

    puts("PASS: a named pad holds its player while it is connected; without it, a pad nobody named takes that player");
    return 0;
}
"""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cc", default=None)
    a = p.parse_args()
    pad = (ROOT / "host" / "pad_sdl.c").read_text(encoding="utf-8")
    code = "\n".join((
        PRELUDE,
        re.search(r"^#define MAX_PADS \d+$", pad, re.M).group(0),
        PADS,
        re.search(r"^static SRWLOCK want_lock = SRWLOCK_INIT;$", pad, re.M).group(0),
        re.search(r"^static char want_name\[4\]\[128\];$", pad, re.M).group(0),
        block(pad, "void hos_sdl_player_pad("),
        block(pad, "int hos_sdl_player_wanted("),
        block(pad, "static void assign_players("),
        MAIN))
    cc = parse_compiler(a.cc) if a.cc else compiler_command("CC", "gcc", "clang")
    if not cc or not cc[0]:
        raise SystemExit("missing C compiler (set CC or install gcc or clang)")
    with tempfile.TemporaryDirectory(prefix="wondershot-player-pad-names-") as tmp:
        src = Path(tmp) / "t.c"
        src.write_text(code, encoding="utf-8")
        exe = Path(tmp) / "t.exe"
        subprocess.run(cc + ["-std=c11", "-Wall", "-Wextra", "-Werror", "-o", str(exe), str(src)], check=True)
        r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
        if r.returncode:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
