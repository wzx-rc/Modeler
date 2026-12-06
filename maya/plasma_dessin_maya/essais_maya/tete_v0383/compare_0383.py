import json,sys,os
J=sys.argv[1]
def load(p):
    try: return {d["etape"]:d for d in json.load(open(p,encoding="utf-8"))["etapes"]}
    except Exception as e: return {}
src={"0.38.0":{("coche","levre_nez"):J+r"\v0380c\essai.json",("coche","viseur"):J+r"\v0380b\essai.json",("decoche","levre_nez"):J+r"\v0380d\levre_nez\essai.json",("decoche","viseur"):J+r"\v0380d\viseur\essai.json"}}
for v,d in (("0.38.1","v0381"),("0.38.2","v0382"),("0.38.3","v0383")):
    src[v]={(s,z):J+"\\%s\\snap_%s_%s\\essai.json"%(d,s,z) for s in ("coche","decoche") for z in ("levre_nez","viseur")}
steps=["b_polyline_romain","b_polyline_face","c1_draw_curve_5_clics_romain","c1_draw_curve_5_clics_face","c2_draw_curve_auto_path_romain","c2_draw_curve_auto_path_face","d_polyline_face_vers_cote","f_cercle_start","f_cercle_zone_plate"]
out={}
for s in ("coche",):
    for z in ("levre_nez","viseur"):
        for e in steps:
            rows=[]
            for v in ("0.38.0","0.38.2","0.38.3"):
                d=load(src[v][(s,z)]).get(e)
                if not d: continue
                m=d.get("mesure") or {}
                if d.get("erreur"): rows.append("  %s ERREUR %s"%(v,d["erreur"][-200:])); continue
                dv=m.get("devant_le_scan_cm_min_median_max") or [None,None,None]
                ec=d.get("ecart_points_enregistres_aux_ancres_cm")
                rows.append("  %s clic_max=%s ancres=%s ecran_px=%s derriere=%s/%s (max %s) devant_max=%s saut=%s angle=%s long=%s pts_courbe=%s"%(v,max(ec) if ec else "-",d.get("ancres_enregistrees"),m.get("ecart_max_a_la_droite_a_l_ecran_px","-"),m.get("points_caches_derriere_le_scan"),m.get("points"),dv[0],dv[2],m.get("saut_profondeur_max_cm"),m.get("angle_max_entre_segments_deg"),m.get("longueur_3d_cm"),d.get("points_de_courbe")) + ((" | from=%s fit_apres=%s rayon=%s/%s coin=%s"%(d.get("circle_from"),d.get("fit_coche_apres_clic_Start"),d.get("rayon"),d.get("rayon_attendu"),d.get("depart_sur_le_coin_du_carre"))) if e.startswith("f_") else ""))
            if rows: print("## snap %s | %s | %s"%(s,z,e)); print("\n".join(rows))
for s in ("coche",):
    for z in ("levre_nez","viseur"):
        p=src["0.38.3"][(s,z)]
        try:
            o=json.load(open(p,encoding="utf-8")); print("0.38.3",s,z,"version",o["version"],"erreurs",len(o["erreurs"]),[d["etape"] for d in o["etapes"] if d.get("erreur")]); a=o["etapes"][0]; print("   snap",a.get("snap"),"auto_side",a.get("auto_side"),"offset",a.get("offset"),"cote",a.get("cote"))
            e=[d for d in o["etapes"] if d["etape"]=="e_edition_un_point"]
            if e: print("   edition",e[0].get("deplacement_par_point_cm"),e[0].get("troncon_0_1"))
        except Exception as ex: print("manque",p,ex)

