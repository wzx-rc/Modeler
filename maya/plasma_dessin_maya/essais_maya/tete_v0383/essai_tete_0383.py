# Essai 0.38.3 : Snap Grid + Lines coches seulement, zones levre / nez et viseur (memes modules que 0.38.1 / 0.38.2).
import os
def run(out_dir, log):
    import essai_tete_0381_viseur as v, essai_tete_0381_levre as l
    for m, sub in ((l, "levre_nez"), (v, "viseur")):
        m.SNAP = True; o = os.path.join(out_dir, "snap_coche_" + sub); os.makedirs(o, exist_ok=True); log("partie snap_coche " + sub); m.run(o, log)
