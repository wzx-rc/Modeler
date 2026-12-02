# -*- coding: utf-8 -*-
"""python3 pack.py out.obj : every piece of the jetpack retopo in one OBJ, in the scan OBJ's own units and axes
(it sits on the imported scan as it is)."""
import sys
from kit import write_obj
import exhaust, nacelle, plate, top, tank, side
MODS = (exhaust, nacelle, plate, top, tank, side)

def pieces(): return [(name, fn()) for mod in MODS for name, fn in mod.PIECES]

if __name__ == '__main__':
    P = pieces(); write_obj(sys.argv[1], P)
    print(len(P), 'pieces', sum(len(F) for _, (V, F) in P), 'quads')
