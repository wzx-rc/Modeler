# Essai 0.38.0, reglages de Romain (Auto side et Snap decoches) : zone du viseur puis zone levre / nez.
import os
def run(out_dir, log):
    import essai_tete_0380d1, essai_tete_0380d2
    for m, sub in ((essai_tete_0380d1, "viseur"), (essai_tete_0380d2, "levre_nez")):
        o = os.path.join(out_dir, sub); os.makedirs(o, exist_ok=True); log("partie " + sub); m.run(o, log)
