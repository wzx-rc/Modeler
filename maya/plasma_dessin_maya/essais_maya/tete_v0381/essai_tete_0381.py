# Essai 0.38.1 : Snap Grid + Lines coches puis decoches, zones levre / nez et viseur, cercles.
import os
def run(out_dir, log):
    import essai_tete_0381_viseur as v, essai_tete_0381_levre as l
    for snap, nom in ((True, "snap_coche"), (False, "snap_decoche")):
        for m, sub in ((l, "levre_nez"), (v, "viseur")):
            m.SNAP = snap; o = os.path.join(out_dir, nom + "_" + sub); os.makedirs(o, exist_ok=True); log("partie " + nom + " " + sub); m.run(o, log)
