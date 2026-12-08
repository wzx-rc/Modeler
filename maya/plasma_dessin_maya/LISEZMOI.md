# PLASMA · Force Lines (v0.41.18)

Fait en v0.41.18 (Romain, 8 déc 6 h 22 : « l'axe défini on s'en fout, moi je veux juste click et il me fait un plan ») : en WZX Retopo, **Flat plane pris dans l'axe de la face cliquée** (sa normale, vers l'œil), plus celui de la vue ; si le plan ajusté s'en écarte de plus de 70°, il est refait dans son propre axe. Un clic sur le scan donne donc un plan, quelle que soit la vue ; la souris est lue sur le plan sous elle. WZX_Retopo_0.2.18.

Fait en v0.41.17 (Romain, 8 déc 6 h 19 : « Le FastPlane le veut pas, quel est la cause ? », message « almost parallel to the projection axis (87 deg) ») : en WZX Retopo, **Flat plane pris dans l'axe de la vue** (`controller._pick_plane`) : il était comparé à l'axe du dernier dessin (son plan propre), et WZX n'a plus de côté de projection à changer. Une face vue presque par la tranche depuis la vue : message « turn the view to face it ». WZX_Retopo_0.2.17.

Fait en v0.41.16 (Romain, 7 déc 18 h 23-18 h 27, relevés `etat_maya_scan_1823.json`, `1827`, `1830`) : **les deux poignées d'une tangente de Pen flottent à la profondeur de leur point, sur un même axe** (la poignée tirée gardait la place lue sur le scan sous la souris, 9,65 cm plus profond : `Lifter.unanchor`, `session._float_handles`) ; **seuls les points de force d'une ligne qui suit le scan gardent une place sur le scan** (`session._only_force_anchors` : un point de ligne avec une vieille place lue derrière le bord d'une plaque tirait la ligne en pointe de 20 cm) ; la poignée de rayon d'un point arrondi ne flotte plus (`Lifter.unfloat` : le point de ligne sous elle prenait sa profondeur, 3 cm en retrait) ; **points des arrondis (Fillet Points) de nouveau affichés**, points de segmentation toujours cachés (`Pending.fillet_marks`, `ov.fillet_marks`, data `curve.fillet_marks`, `dessin_vue._fillet_dots`) ; **Fill WZX sur un scan : toujours sur le plan propre des lignes, le bord du maillage sur les lignes** (`controller._fill_quads`) : rempli dans le 2D de la vue, chaque sommet du bord tombait sur le scan le long de la vue, jusqu'à 3,56 cm de la ligne. Rejeu de son dessin sur le scan : 315 quads, angle min 38°, bord à 0,00 cm de la ligne, intérieur à 0,30 cm du scan. WZX_Retopo_0.2.16. 609 tests.

Fait en v0.41.15 (Romain, 7 déc ~18 h : « Oui, continue » à « renforcer le Fill sur les cas qui échouent encore ») : banc de 450 Pen fermées au hasard (V, L, U, encoche, convexe ; coins vifs, arrondis, arrondis minuscules), réussi = 0 quad retourné et angle min > 15°. **246 réussis en 0.2.12, 331 en 0.2.14, 441 en 0.2.15.** Trois règles générales : **une forme concave remplie d'un seul bloc avec des quads écrasés dans ses coins rentrants (< 20°) essaie aussi la découpe depuis ses coins rentrants, le meilleur maillage est gardé** (`assembly.POOR_ANGLE`, `_better` ; pas pour une voisine fermée sur une forme, son bord doit rester exact) ; **un coin arrondi compte comme un coin d'un patch** (`lignes._corners` : suite de points qui tournent dans le même sens, 50° ou plus en tout, coin à son milieu ; un L ou une encoche aux bouts arrondis était refusé) ; **arrondis minuscules fondus même quand ils font la majorité des points** (`assembly._tiny_runs` : référence = le côté atteint à la moitié du tour, une suite de côtés plus courte que 5 % de lui = un point ; un vrai arrondi garde ses points). Reste sur le banc : 9 formes à bouts arrondis où des quads le long de l'arc descendent à 11-15°. WZX_Retopo_0.2.15. 605 tests.

Fait en v0.41.14 (Romain, 7 déc 17 h 36 : « sur scène ouverte le fill path échoue », relevé `etat_maya_scan_1736.json`, « No clean fill found… 24 flipped ») : **un coin rentrant arrondi compte comme un coin rentrant** (`autocut.reflex_corners` : suite de points qui tournent vers l'extérieur, ≥ 25° en tout, coupe depuis son milieu) ; **points d'un arrondi minuscule fusionnés** (`assembly._no_specks`, < 5 % du côté médian). Sa Pen : 288 quads, angle min 31°, 0 retourné. WZX_Retopo_0.2.14.

Fait en v0.41.13 (Romain, 7 déc 17 h 13, relevé `etat_maya_scan_1714.json` : « des lignes qui veulent suivre le scan au lieu de faire une tension lissée entre 2 points ») : **la courbure d'un tronçon entre deux points de force est une corde tendue posée sur le scan** (`Lifter._span_bow`) : elle s'appuie sur ce qui dépasse de la droite (sphère, bosse) et enjambe ce qui est dessous (creux, grain) ; une seule arche, jamais de S, légèrement lissée. Sur son dessin : 2 inflexions au lieu de 4. **Points linéaires de la Pen dessinés en carré** (rôles `point_sq` / `hot_sq`). WZX_Retopo_0.2.13.

Fait en v0.41.12 (Romain, 7 déc 16 h 46 : « désactive le relax par défaut ») : case Relax de PATCH décochée à l'ouverture de la palette WZX. WZX_Retopo_0.2.12.

Fait en v0.41.11 (Romain, 7 déc 16 h 32 : « on doit pouvoir ajouter plusieurs paths au maillage facilement ») : **Fill d'un trait voisin = il rejoint le maillage existant**. Un trait libre (sélectionné, ou rien de sélectionné) qui se ferme sur une forme déjà dans un Path Container rejoint ce container, et son maillage est refait avec lui : un seul maillage soudé (`controller._neighbour_container`). Si la forme n'a pas encore de maillage, elle vient avec le trait dans le nouveau container (`_neighbour_free`). WZX_Retopo_0.2.11.

Fait en v0.41.10 (essai PC 0.41.9 sur la tête, `essais_maya/mitoyen_v0419/`) : **un point accroché sur le point d'un dessin fait dans une autre vue garde sa place sur le scan** (`Lifter.anchored`, appelé par `scene._read_points`) : il n'avait pas d'ancre, le recalage sur le plan propre (`_refit_frame`) le posait sur l'ancre voisine (crochet, 3D faux, Fill refusé ou vrillé). **Voisine remplie seule** : ses bouts posés entre deux points de la forme déjà maillée vont au point le plus proche (aucun sommet en T sur son maillage) ; une voisine d'une voisine prend les deux en contexte (`mitoyen.hosts_of` suit les traits ouverts). Rejeu des données de l'essai (A + V2) : ensemble 272 quads soudés ; V2 seule 65 quads, 3 sommets communs exacts avec A, 0 sommet en T. WZX_Retopo_0.2.10.

Fait en v0.41.9 (essai PC, 7 déc 16 h 20) : **la palette WZX ne s'ouvrait plus depuis la 0.41.6** (`refresh` réutilisait `sel`, la sélection, pour l'offset de la sélection, puis `sel.get(...)` plantait). Nom propre `sel_off`, test `test_v0419_palette_opens`. Texte d'aide du Pen mis à jour (Maj + clic = ajout de point, poignée d'arrondi, départ sur le point d'une autre ligne). WZX_Retopo_0.2.9.

Fait en v0.41.8 (Romain, 7 déc 15 h 45, relevé `etat_maya_scan_1547.json`) : **enchaîner une courbe sur une existante** : outil allumé (WZX), un clic sur un dessin enregistré commence le nouveau dessin là, accroché à son point (il ouvrait l'autre en édition) ; `draw_with` ne laisse plus d'édition en cours. **Arête partagée** (`core/mitoyen.py`, `assembly._fill_shared`) : un trait ouvert dont les deux bouts sont sur une forme fermée, tracé hors d'elle, dessine sa voisine avec le tronçon de cette forme ; elle est remplie avec les sommets mêmes du maillage de l'hôte sur l'arête, le tout soudé en un seul maillage (pas de sommet en T) ; voisine d'une voisine aussi. Seul le trait sélectionné : la forme hôte vient en contexte (`mitoyen.hosts_of`, lu en 3D), seul le côté du trait est rempli, avec les points de l'hôte sur l'arête. Sur le scan, les sommets de l'arête partagée restent sur la ligne. Non géré : un trait posé sur deux formes différentes. WZX_Retopo_0.2.8. 591 tests.

Fait en v0.41.7 (Romain, 7 déc 15 h 42, relevé `etat_maya_scan_1544.json`) : **Pen, Maj + clic sur la ligne ajoute un point** (`session._pen_insert_hit` / `_pen_insert_press`, `Pending.curve_insert`) : un « + » au curseur et le point montré avant le clic ; sur un tronçon droit le point est Linear, sur un tronçon courbe il prend une poignée le long de la ligne. **Point arrondi simplifié** : sa poignée de rayon est sur l'arc (son milieu), sans trait vers le point ; Maj + glisser dessus règle ses segments (Ctrl aussi), le point jaune ne change pas. **Tronçon entre deux points Linear = ligne droite en 3D** d'un point à l'autre ; elle ne monte que là où le scan la cacherait (partie ronde). Sur son dessin : le tronçon 6-7 descendait de 1,4 cm dans un creux, il est droit. WZX_Retopo_0.2.7. 573 tests.

Fait en v0.41.6 (Romain, 7 déc 15 h 33, après la 0.2.5 : « Ça fonctionne ! ») : WZX Retopo **cache la flèche bleu ciel d'offset** (`settings.offset_arrow`, PLASMA la garde) ; **poignées de la Pen en violet** (traits et pastilles, comme les lignes guides) ; **points de segmentation cachés** sur les dessins, montrés seulement pendant un réglage des segments (Ctrl / Maj + glisser) et 1,5 s après un changement de Segments dans la palette (`settings.seg_dots_on_change`, `session.seg_dots_shown`, `dessin_vue.SHOW_DOTS`) ; **slider Offset dynamique** : un point sélectionné ou le dessin en cours / en édition suit le slider en direct (`session.offset_target` / `selection_offset` / `set_selection_offset`), sans sélection il règle l'offset des prochains dessins. Pas essayé dans Maya. WZX_Retopo_0.2.6. 565 tests.

Fait en v0.41.5 (Romain, 7 déc 14 h 46, tête d'ork, relevé `etat_maya_scan_1448.json` : « la ligne entre 2 points vrille quand je bouge le curseur [...] il ne devrait rien y avoir d'autre qu'une interpolation entre les points », « un très léger glissé ça fait un petit bézier, il faut que ça fasse un Linear », « simplifier le calcul et rendre plus robuste le Pen Draw ») : **WZX Retopo, la ligne entre deux points de force est une interpolation** (`Lifter._follow` refait, `Lifter._span_bow`) : sa forme vue du dessin est la courbe tracée, rien d'autre ; sa profondeur va droit d'un point de force à l'autre, plus une seule courbure douce lue sur le scan (24 lectures par tronçon, lissées jusqu'à ne garder que ce qui est plus long qu'un demi-tronçon : le grain du scan ne passe pas, une sphère est suivie) ; un trou ou un vide sous la ligne n'est pas lu (elle l'enjambe), une paroi vue de côté non plus, le scan au-dessus de la ligne tire 12 fois plus que celui d'en dessous ; l'offset suit une normale qui tourne d'un point de force à l'autre. Plus aucun point de la ligne n'est posé sur le scan entre deux points de force (0.41.3 : chaque point de la ligne lisait le scan sous lui). Un tronçon qui ne change pas n'est pas relu ; la ligne pendant le geste est celle qui est gardée. Entre deux points de force de part et d'autre d'un relief (nez, oreille) la ligne passe dessous : ajouter un point dessus. **Pen, léger glissé = point Linear** : la poignée ne naît qu'au-delà de 18 px du clic (`settings.pen_handle_px`), revenir près du clic la retire. Rejeu de son dessin sur la vraie tête hors Maya : 18 coudes de plus de 20° → 0 (max 3° hors points du dessin), et pour une poignée déplacée de 0,04 cm la ligne bouge de 0,07 cm, 0,05 vue de la caméra (avant : jusqu'à 2 cm) ; 60 Pen au hasard sur la tête, 4 vues : coude médian 80° → 13°. Sphères des relevés 1408 / 1416 : 0,20-0,67 cm et 0,27-0,59 cm au-dessus. Pas essayé dans Maya. WZX_Retopo_0.2.5. 557 tests.

Fait en v0.41.4 (Romain, 7 déc 14 h 35 : « Keep curve segments doit prendre en compte les points du fillet vertex », relevé 1437 : 2 points de la courbe sur 31 tombaient sur le bord du Fill) : **Keep curve segments garde tous les points d'une Draw Curve** (points de segmentation et points des arrondis) comme sommets du bord du Fill (`fill.respected` / `fill_single` avec `DRAWN_CURVES`) ; un nombre impair de points reçoit un point au milieu du plus long côté (`assembly._even_count`). Rejeux : 31 / 31, 27 / 27, 37 / 37 points gardés (avant : 2-14). Décoché : comme avant. WZX_Retopo_0.2.4. 545 tests.

Fait en v0.41.3 (Romain, 7 déc 14 h 07-14 h 10, sphère, relevés 1408 / 1416 : « Un Bevel point détruit le reste de la courbe », « Le path ne suit pas du tout » ; le Fill suivait) : **WZX Retopo, la ligne suit le scan comme le bord du Fill** (`Lifter.follow_scan`, `Lifter._follow`) : chaque échantillon de la courbe dessinée est posé sur le scan dans l'axe du plan propre du dessin, les points de force exactement où ils ont été pris ; la profondeur est lissée sans jamais passer sous le scan (elle enjambe creux et bruit), puis l'offset le long de la normale. Plus de ligne « pure » en l'air (PLASMA la garde). L'ancrage de l'arc d'un point arrondi (0.41.1) ne prend plus que les points hors de la ligne d'avant l'arrondi, et pas en WZX. Rejeux hors Maya : point arrondi de 17 cm, ligne 0,27-0,44 cm au-dessus de la sphère (avant : coudes de 20-33° partout, jusqu'à 6,8 cm) ; Pen de 6 points, 0,27-0,59 cm (avant : 22 cm). WZX_Retopo_0.2.3. 545 tests.

Fait en v0.41.2 (Romain, 7 déc 13 h 59 : « La topo produite est bien, il manquerait juste un Relax comme à droite ») : **Relax après le Fill** (`core/relax.py`, case Relax de PATCH dans WZX Retopo, cochée par défaut ; PLASMA sans) : chaque sommet libre va vers le centre des faces voisines pondéré par leur aire, les tailles s'égalisent, mêmes arêtes ; le bord, les traits intérieurs et les boucles de maintien restent en place ; recul si une face se retournerait. Un lissage laplacien ne changeait rien (le Fill l'est déjà). Sur la forme de sa sphère : rapport plus grand / plus petit quad 35 → 7,7, angle min 37 → 40°. Aussi pour Update et le Fill sur son plan propre. WZX_Retopo_0.2.2. 543 tests.

Fait en v0.41.1 (Romain, 7 déc 13 h 50, sphère lue `etat_maya_sphere_1350.json`) : **point arrondi d'une Pen sur le scan** : son arc remplace le point sur la ligne et n'avait aucune place sur le scan (3 ancres pour 4 points de force) ; les deux tronçons qui le touchent partaient jusqu'à 10,6 cm de la sphère, et le Fill avec. Les points de l'arc prennent maintenant leur place sur le scan à côté du point arrondi, le long de sa normale (`Lifter.place_along`, `session._anchor_derived`). Rejeu de son dessin hors Maya : ligne entre 0,17 et 0,78 cm au-dessus de la sphère (avant : 10,65). WZX_Retopo_0.2.1. 539 tests.

Fait en v0.41.0 (Romain, 7 déc 12 h 44, carte « dessin tout en 3D, sans aucun axe » : Oui) : **WZX Retopo dessine sans axe du monde**. Repère libre (`surface.Frame` nommé « @ » + ses vecteurs, toute direction ; les repères d'axe +Y, -X... inchangés pour PLASMA) : un nouveau dessin sur le scan prend la direction de la vue au premier clic ; une Pen enregistrée passe dans son propre plan (plan moyen des points posés sur le scan) dès que la vue la raccourcit (`session._refit_frame`, `settings.own_plane`) : les points gardent leur place sur le scan, les poignées tournent avec ; un anneau autour d'une sphère vu de face (une ligne plate) redevient un cercle dans son plan. Tout le moteur passe par `Frame.coord` / `box2d` / `coord_range` au lieu de l'indice d'axe (pose sur le scan, poignées en l'air, flèche d'offset, plan cliqué, ajustements, Fill). **Offset côté caché** : sur la face qui ne regarde pas la caméra, l'offset suit la normale au lieu de la ligne de vue (qui entrait dans le scan), fondu entre les deux (`pose3d.offset_vector`). Hors Maya : anneau incliné autour d'une sphère, ligne entre 0,3 et 0,95 au-dessus, jamais dedans. Pas essayé dans Maya. WZX_Retopo_0.2.0. 538 tests.

Fait en v0.40.9 (Romain, 7 déc 12 h 37 : « Enlève le fait qu'il y ait un côté auto ou un plan -X etc, on n'a pas besoin de ça ») : **WZX Retopo sans côté** (`controller.side_free`, mis par la palette) : plus de côté affiché dans la vue ; le dessin est gardé vu depuis la caméra (axe le plus proche de la vue au premier clic) et non plus depuis la surface sous le clic ; le Fill et Update prennent toutes les lignes quel que soit leur côté (remplies sur leur propre plan, posées sur le scan) ; éditer un dessin d'un autre côté ne demande rien. Le moteur garde un axe interne pour chaque dessin (pas encore de dessin tout en 3D). PLASMA inchangé. WZX_Retopo_0.1.9. 529 tests.

Fait en v0.40.8 (Romain, 7 déc 12 h 22, Pen fermée sur une sphère, scène lue) : **segmentation régulière de la Pen** : chaque tronçon est coupé en morceaux de même longueur le long de la courbe (avant : coupe à pas égal en t, points serrés aux deux bouts, 0,06 cm à côté de 14 cm), les tronçons droits sont coupés aussi ; les points de force restent. **Fill d'une forme dessinée autour du scan** : vue dans l'axe de son dessin (côté auto -X pour une forme sur l'avant de la sphère), la forme se repliait sur elle-même et le Fill ne trouvait pas de place (« no room for a centre patch ») ; quand elle entoure bien moins dans cet axe que sur son propre plan moyen, ou que le Fill échoue, elle est remplie sur son plan moyen, les sommets du bord sur la ligne, ceux de l'intérieur posés sur le scan à l'offset, faces vers l'extérieur (`air.side_on`, `air.fill_on_scan`, `controller._fill_scan_plane`). Hors Maya sur son dessin (sphère refaite d'après les points) : 2 277 quads, angle min 65°, 0 retourné. Pas essayé dans Maya. WZX_Retopo_0.1.8. 527 tests.

Fait en v0.40.7 (Romain, 7 déc 11 h 34-11 h 36, sphère lue : tronçon de fermeture à 16 cm de la sphère, poignée de 26 cm du dernier point) : **fermeture d'une Pen (WZX Retopo) = tronçon END → START droit d'office** (`p.straight.add(0)`), plus interpolé avec les poignées. **Flèche d'offset saisissable** au clic gauche et au clic milieu : prise plus large (10 px, un peu au-delà de la pointe), et la flèche telle que dessinée sert à la saisie (`_gizmo_last`). WZX_Retopo_0.1.7. 519 tests.

Fait en v0.40.6 (Romain, 7 déc 10 h 58, sphère) : **sur le scan, une seule flèche bleu ciel** sur le point de force sélectionné = son offset propre (tirer / pousser le long de la normale du scan, jamais dans le scan ; `session.offset_on`, `Lifter.raised` sur ancre, clés de `pure_line` décalées) ; plus de flèches U / V sur le scan (un point déplacé par elles perdait son ancre : piste du pli à la fermeture). **Slider Offset global** dans WZX Retopo (Support), défaut 0,3 au lieu de 0,1. **Ligne levée** : enveloppe lissée juste au-dessus de ce qui la cache, au lieu de la bosse sinus divisée par sin(πt) (7 cm au-dessus de la sphère). **Édition directe** : en mode édition, presser sur un point d'un dessin enregistré l'ouvre et le saisit d'un seul geste. WZX_Retopo_0.1.6. 517 tests.

Fait en v0.40.5 (Romain, 7 déc 10 h 35, scène lue : 256 points de segmentation sur 404 collés au scan, 205° de zigzag sur un tronçon) : **sur le scan, ligne pure entre les points de force** : les points posés (ancres) restent sur le scan ; entre deux, la ligne est interpolée, courbée par la courbure du scan aux deux bouts (`pose3d.pure_line`, déjà utilisée par cercle / rectangle), levée d'une seule bosse douce là où le scan la cacherait ; plus aucun point de segmentation pressé sur le scan (`Lifter._lay`). Même ligne à l'aperçu et à l'enregistrement. Rejeu des ancres de sa courbe hors Maya (sans le scan) : les angles restants hors points de force sont ceux de la Bézier à 6 segments. WZX_Retopo_0.1.5. 515 tests.

Fait en v0.40.4 (Romain, 7 déc 9 h 55) : **WZX Retopo, une Pen ouverte en édition ne se continue plus** : pas de ligne d'aperçu vers le curseur, un clic près de la ligne ne pose pas de point (`session._edit_only`) ; pour la prolonger, reprendre l'outil Pen. **Pen, Maj + glisser sur un point Bézier** : le point redevient un coin (poignées retirées) puis s'arrondit. **Points restés au sol** sous une ligne levée en Ground : ses points sont dessinés sur la ligne levée (`dessin_vue`). WZX_Retopo_0.1.4. 513 tests.

Fait en v0.40.3 (Romain, 7 déc 9 h 43) : **WZX Retopo, mode dessin / mode édition** : un dessin fini (Pen fermée, cercle, rectangle), W, ou un nouveau clic sur l'outil allumé = le dessin est enregistré et reste en édition, aucun bouton Pen / Circle / Rectangle allumé (mode édition : un clic dans le vide ne dessine rien, un clic sur une ligne l'édite) ; recliquer un outil pour dessiner un nouveau composant (`settings.edit_after_draw`, `session.drawing`, `draw_with` / `draw_off`, palette PLASMA inchangée). **Ground : points en 3D** : sans scan, le manipulateur a une 3e flèche (normale du plan) qui lève le point ; la ligne prend une hauteur interpolée entre les points, cercle et rectangle montent entiers (`core/hauteurs.py`, `Lifter.rise`, data `heights`) ; un point levé saisi reste à sa hauteur sous la souris ; le Fill passe alors par le remplissage « traits dans l'air ». WZX_Retopo_0.1.3. 510 tests.

Fait en v0.40.2 (Romain, 7 déc 9 h 17) : **manipulateur de point de Curve** : un clic sur un point de la Curve en cours le sélectionne, deux flèches de 56 px apparaissent (axes U / V du plan de dessin, couleurs des axes Maya, jaune au survol) ; glisser une flèche déplace le point sur cet axe seul, un Ctrl+Z par déplacement. WZX_Retopo_0.1.2. 500 tests.

Fait en v0.40.1 (Romain, 7 déc 9 h 10-9 h 12) : **Pen**, un point arrondi a une poignée orange sur son arc (glisser = rayon, jusqu'au point = vif ; Ctrl + glisser = segments de cet arrondi seul, enregistrés par point) ; **couleurs** : traits et icônes de l'Outliner vert-jaune #cbcd28, maillages bleu #00abee, poignées orange, palette WZX Retopo aux mêmes couleurs (WZX_Retopo_0.1.1) ; **Fill, gabarit « boîte arrondie »** (`core/gabarits.py`, le découpage de l'IA du banc devenu règle) : contour convexe à 4 côtés droits + 4 arcs = coins en 3 patchs, bandes, grille (bord gardé, 53-72° hors Maya, planche `captures/fill_gabarit_boite_arrondie_v0401.png`). 497 tests.

Fait en v0.40.0 (Romain, 7 déc 8 h 48) : **WZX Retopo**, une palette simple sur le même moteur (`plasma_dessin.retopo()`, fenêtre `WZX_Retopo_0.1.0`, bouton vert pomme dans la shelf à droite du bouton PLASMA). En haut Ground / Scan / Flat plane, un liseré, puis deux modes : **DRAW** (vert pomme) = Pen, Circle, Rectangle + Segments (6 par défaut : réglé avant, la prochaine ligne part avec ; ligne active : la change ; Pen = par portion courbe, Circle = autour, Rectangle = chaque coin arrondi) ; **PATCH** (bleu) = Fill, Update, Rings, Support, Size, Keep curve segments, Auto update. Pas de grille (accroche aux points gardée), côté du scan automatique. Rendu hors Maya : `captures/wzx_retopo_v0400.png`. 491 tests.

Fait en v0.39.6 (Romain, 8 h 42) : Draw Curve en **Pen** : Maj + glisser sur un point l'arrondit (arc tangent aux deux côtés, rayon borné à la moitié des côtés voisins, retour à 0 = coin vif, enregistré et relu) ; Ctrl + glisser règle les segments (un Ctrl + clic pose toujours un point sans accroche) ; Ctrl + glisser une poignée la casse toujours. 485 tests.

Fait en v0.39.5 (Romain, 8 h 08 : rectangle sur une sphère « pas fluide [...] une ligne logique entre 2 points qui se sert du scan pour donner une curvature [...] un trait pur ») : rectangle et cercle posés sur un scan courbe : leurs coins sont pris sur le scan (vus de l'œil), et entre deux coins le trait est une courbe pure qui part et arrive dans le plan du scan à chaque coin (plus aucun échantillon collé au scan entre eux ; relevé en douceur seulement si le scan le cacherait). Même ligne pendant le dessin et après W, sommets sur la ligne. Sphère hors Maya : 0,100 à 0,106 cm du scan, aucune cassure au-delà de 0,5° hors des 4 coins. Les accroches autour du curseur ne sont plus dessinées (les petits points à côté des lignes). 480 tests.

Fait en v0.39.4 (Romain, 6 h 39, Pen fermée sur la plaque de la mâchoire) : les points roses d'un dessin enregistré (sommets du futur bord) sont les points de la ligne posée (ils étaient relevés le long de l'axe, à côté d'elle) ; les poignées de Draw Curve (tangentes de Pen, rayon de Round) restent à la profondeur de leur point, en l'air, au lieu de tomber sur le scan, et suivent la souris sur ce plan ; poignées jaune vif sur un anneau sombre, plus grosses ; **Fill d'une forme seule concave** (V, L, encoche) : coupée depuis ses coins rentrants jusqu'au bord d'en face, puis remplie en patchs soudés (la plaque : 306 quads, aucun retourné, angle mini 31°). 480 tests.

Fait en v0.39.3 (Romain, 6 h 24 : « il fallait supprimer Arcs mais garder Pen » ; essai de la 0.39.2) : palette Points / Round / Pen / Lazy (Arcs retiré, Pen revenu) ; Round : la poignée de rayon est poussée hors du coin le long de la bissectrice (au moins 1/5 du côté le plus court de la courbe : sur un coin presque plat, les deux poignées étaient à 3 px), le rayon suit la main un pour un (30 px menaient au maximum), message du rayon pendant le glissé ; Lazy : l'intensité lisse aussi l'ajustement (×1 à 0 %, ×7 à 100 %) ; Arcs : plus d'arête de longueur 0. 472 tests.

Fait en v0.39.2 (Romain, 7 déc 6 h 03) :
- **Round** : chaque coin a son rayon ; la poignée blanche sur la courbe (milieu de l'arrondi) déplace le coin, la poignée sable (le coin lui-même, à l'écart) règle son rayon (vers la courbe : plus rond ; Maj : tous les coins) ; le glissé du milieu règle tous les coins ; un rayon ne dépasse jamais ce que son coin admet ;
- **W, Q, Entrée** valident la courbe et en sortent, prêt pour une nouvelle (plus d'édition automatique après W pour les lignes ; un clic sur une ligne l'édite) ; Q sans dessin en cours reste l'outil Select de Maya ;
- **Pen** retiré de la palette (Points / Round / Arcs / Lazy) ;
- **Lazy** : curseur Intensity (longueur de la corde, 100 % = 60 px) ;
- Points / Lazy : segments de chaque portion selon sa longueur (plus d'arêtes de 0,02 cm à côté d'arêtes de 0,3).
468 tests.

Fait en v0.39.1 (essai de la 0.39.0) : Round posé sur le scan (ses coins cliqués ne sont pas sur sa ligne : chaque point de ses arrondis prend sa place à côté du coin cliqué le plus proche, il flottait de 0,8 cm), rayon de Round borné au plus grand que ses coins admettent ; un point déplacé de son clic (Maj en Arcs) prend aussi sa place ; message de Lazy ; boucle Freehand sans coude à la jonction. 467 tests.

Fait en v0.39.0 (choix de Romain sur les maquettes, 7 déc 5 h 31) : Draw Curve a une rangée **Mode** dans la palette :
- **Points** : le mode d'avant (la courbe passe par chaque clic ; Auto Path reste ici) ;
- **Pen** : clic = coin, clic-glissé = point lisse et ses deux poignées, Ctrl + glisser une poignée = la casser (ce côté seul), Ctrl + clic = point lisse automatique ;
- **Round** (Rounded Polyline) : des coins comme une Polyline, un seul rayon les arrondit tous (poignée sable ou glissé du milieu), le rayon est gardé pour la suivante ;
- **Arcs** (Tangent Arcs) : chaque clic ajoute un arc tangent au morceau d'avant ; Maj + clic = morceau droit tangent ; clic-glissé sur le 1er point = sa direction ; segments par quart de tour (arêtes régulières) ;
- **Lazy** (Lazy Stroke) : glisser, le crayon suit la souris au bout d'une corde de 20 px, les tremblements restent sur la corde ; au relâché, une courbe propre à peu de points.
Le mode est enregistré avec la courbe (édition dans son mode). Freehand (0.38.8) : un point sur 4 ancré sur le scan (moins anguleux), Segments changé après W garde ses ancres. 463 tests.

Fait en v0.38.7 (essai de la 0.38.6) : chaque point de la ligne Freehand enregistrée prend sa place sur le scan depuis le trait (elle n'avait qu'une ancre et se reposait de travers, 0,19 cm et un coude de 148°), aussi après un changement de Segments ; sur un scan, plus de deuxième courbe fine posée à part sous la ligne. 453 tests.

Fait en v0.38.6 (essai de la 0.38.5) : les points d'une Draw Curve sont dessinés sur leur clic (décalés vers l'œil, plus le long de la normale : le 1er point était à 15 px du clic et le clic pour fermer la courbe le ratait) ; un trait Freehand ou Auto Path qui revient sur son départ se ferme ; la ligne Freehand enregistrée prend deux segments par portion du trait (elle s'écartait de 0,4 cm du trait vu). 452 tests.

Fait en v0.38.5 (essai de la 0.38.4) : les points d'Auto Path sont posés sur le scan là où ils sont (à la profondeur du passage du curseur à côté), plus à l'endroit exact du passage, à quelques pixels : le tour de la plaque du viseur faisait 28 angles de plus de 45°. 445 tests.


# Avant : v0.38.4

Fait en v0.38.4 (Romain, 7 déc 2026 5 h 01 : « Il faut bien garder le tracé qu'on voit en edit mode / Quand je sors de la curve elle change totalement ») :
- La ligne enregistrée est celle affichée pendant le tracé / l'édition (même calcul gardé en mémoire), plus reposée autrement à la sortie.
- Les points d'une courbe devinée (Auto Path, Freehand) prennent l'endroit du scan du passage du curseur le plus proche : une courbe fermée n'est plus reposée depuis son seul point de départ (tronçons vers les rivets et la fente).
- La recherche du scan devant le trait est limitée à 8 % de la taille du scan.
- 444 tests.


# Avant : v0.38.3

Fait en v0.38.3 (essai de la 0.38.2) : Draw Curve et Auto Path reviennent à la pose de la 0.38.0 (les points entre les points cliqués prennent la profondeur interpolée entre eux, pas celle des passages du curseur : en 0.38.1 / 0.38.2 la courbe ondulait jusqu'à 135° et Auto Path flottait). Snap Grid reste ignoré sur un scan (0.38.2), donc les points cliqués gardent leur ancre. 443 tests.


# Avant : v0.38.2

Fait en v0.38.2 (essai de la 0.38.1 sur la tête) :
- **Snap Grid ignoré sur un scan** : la grille, plate le long de l'axe du côté, déplaçait les points jusqu'à 6,6 cm du clic et leur faisait perdre leur place sur le scan. Elle reste active sur le sol et sur un plan plat. Snap Lines (accroche aux points des autres traits) reste actif.
- **Draw Curve / Auto Path** : la profondeur des points sans ancre est reprise seulement juste à côté du passage du curseur (la 0.38.1 cherchait trop loin : courbes qui ondulaient, Auto Path qui flottait).
- **Cercle sur le crâne** : posé sur le scan même quand il en est à plusieurs cm (portée = taille du cercle).
- 443 tests.


# Avant : v0.38.1

Fait en v0.38.1 (essai de la 0.38.0 sur la tête dans le Maya de test) :
- **Snap Grid / Lines** : un point accroché (déplacé du clic) n'a pas d'ancre à lui ; il prend la profondeur de l'endroit où le curseur est passé près de lui (jusqu'à ~5 % de la taille du scan), puis le trait est posé comme les autres. Avant, il retombait sur l'ancienne projection le long de l'axe (sauts de 4 à 7 cm).
- **Auto Path** : les points de la courbe devinée prennent aussi la profondeur du trait glissé (avant, seules les deux extrémités).
- **Vue rasante** : un échantillon qui ne trouve le scan devant lui qu'au-delà de la portée regarde plus loin vers l'œil ; seules les pointes d'un échantillon restent ignorées. Un trait peut encore passer derrière une dent quand il la traverse dans la vue (choix : stable plutôt que sauter dessus).
- **Circle Start** : choisir Center / Edge / Start décoche le Fit du scan (le bouton était grisé). Sur un scan courbe (crâne), le cercle est posé sur le scan le long de la vue ; sur une face plate il reste plat et exact.
- Message de Pick sans sélection.
- 442 tests.


# Avant : v0.38.0

Fait en v0.38.0 (Romain, 6 déc 2026 21 h 46 : « Tout les tracé sont totalement trop perturbé par le scan [...] entre deux point le trait doit rester stable [...] Reprend tout de zero niveau detection », « Option pour le circle de ne pas draw par le centre mais par le point de départ », « Change tout le color scheme, UI comme curve en rouge », 21 h 47 : « Enlève import scan test : à la place mets un slot où on doit pick le mesh input ») :
- **Pose des traits refaite (core/pose3d.py)** : chaque point cliqué garde l'endroit du scan sous la souris (point 3D et normale, devant comme derrière). Entre deux points, le trait part du segment 3D qui les joint et n'est poussé sur le scan que le long de la ligne de vue : à l'écran il reste exactement là où on l'a tracé (droit entre deux clics d'une Polyline), seule sa profondeur suit le scan, lissée sur une bonne partie du morceau. Les petites bosses, fentes et pointes du scan ne sont plus suivies ; le trait ne reste jamais caché sous le scan. Plus de projection le long de l'axe du côté : un trait peut faire le tour du modèle. Les points gardent leur place dans le nœud (`surface.anchors3d`).
- **Circle « Start »** : à côté de Center / Edge, le cercle se trace depuis son point de départ comme le rectangle (un coin de son carré, puis le coin opposé ; cliquer-glisser marche aussi).
- **Couleurs** : accent de la palette et lignes en rouge (au lieu du vert).
- **Input mesh** : le bouton « Import ScanTest » est remplacé par un champ « Input mesh » et un bouton **Pick** (le mesh sélectionné devient le mesh d'entrée).
- Essai 0.37.0 : avec Bevel Path / Tube Path, un clic ailleurs enregistre le dessin édité et ne lit plus le scan sous le clic (faux tube sur une face plate, message « modified » écrasé). Reste : un Bevel Path lu sans morceau droit n'a pas de poignées.
- 440 tests.


# Avant : v0.37.0

Fait en v0.37.0 (Romain, 6 déc 2026 21 h 32 : « Les draw doivent être selectionnable en click dessus (comme ds outliner) / Aussi auto edit mode après creation », « pour tube shift perd la trajectoire du scan », « Tu as pas laissé l'option auto path sur Draw Curve ») :
- **Clic sur un dessin = édition** : avec l'outil PLASMA, un clic sur la ligne d'un dessin (à 8 pixels près) le met en édition, ses poignées affichées. Avec les outils de trait, un clic sur un de ses points reste une accroche (un nouveau trait part de là). Avec Bevel Path et Tube Path, un clic sur un dessin existant l'édite au lieu d'en lire un nouveau.
- **Sélection dans l'Outliner = édition** : un seul dessin PLASMA sélectionné (page DRAW LINES, outil PLASMA ou outil Select de Maya) passe en édition. Avec l'outil Move de Maya, il se déplace comme avant.
- **Édition auto après création** : un dessin validé (W), un Bevel Path ou un Tube Path lu reste en édition, ses poignées affichées. Un clic ailleurs l'enregistre (rien n'est écrit s'il n'a pas changé) et commence le dessin suivant ; W l'enregistre ; Échap le laisse tel qu'il était (attention : Échap annule les changements de l'édition).
- **Tube Path, Maj + glisser un anneau** : la nouvelle extension suit le scan comme un anneau tiré normalement (lecture plus loin tant que c'est un tube, tout droit après). L'ancien anneau reste en jonction.
- **Draw Curve, Auto Path** : la case Auto Path s'affiche aussi pour Draw Curve. Cochée, un trait glissé devient une Draw Curve à peu de points (la vectorisation du Freehand d'avant), poignées éditables ; un clic pose toujours un point.
- 431 tests.


# Avant : v0.36.1

Fait en v0.36.1 (essai de la 0.36.0 dans Maya : capture à l'endroit, rayons justes à 0,01° près, W / Échap / un seul Ctrl+Z OK) :
- Sans clé API, la palette dit « Assist: no API key (set ANTHROPIC_API_KEY, then restart Maya) » au lieu du long texte coupé du paquet.
- L'image envoyée à Claude ne montre plus les textes de l'outil (FREE DRAW, messages, aide) : seulement le scan et les dessins.
- Un Tube Path ou un Bevel Path proposé un peu à côté de l'arrondi est cherché autour du point (6, 12 et 18 pixels de la capture, le plus proche d'abord). Avant, de face, un seul clic sur six tombait sur l'arrondi.
- 424 tests.


# Avant : v0.36.0

Fait en v0.36.0 (Romain, 6 déc 2026 19 h 04 : « l'abonnement Claude Max dispose maintenant de 100$ de crédit API [...] comment les lier dans le script pour assister » ; carte de 20 h 13 : « Bouton Assist ») :
- **Bouton Assist** (DRAW LINES, sous Import ScanTest) : Claude regarde la vue 3D active et le scan, et propose des Tube Path (un clic sur un tube), des Bevel Path (un clic sur un arrondi) et des traits (contours de faces, guides). Les propositions s'affichent en violet par-dessus le scan : **W** les garde (un seul Ctrl+Z les retire), **Échap** les retire. Le champ à côté du bouton est facultatif : ce que Claude doit regarder, avec tes mots (« la poignée », « les arrondis de la face avant »).
- La requête part en arrière-plan : Maya reste utilisable pendant les 20 à 60 s de la réponse, et la caméra peut bouger (les propositions sont replacées avec la vue du moment de la capture). La dernière image envoyée est gardée dans `%USERPROFILE%\.plasma_dessin\assist_capture.png`.
- Modèle : Claude Opus 5.5, effort moyen. Environ 0,10 $ par demande, soit environ 800 demandes avec les 100 $ par mois.
- **À faire une fois** :
  1. Dans claude.ai, Réglages > Facturation : lier le crédit API de l'abonnement à une organisation de la Console (platform.claude.com).
  2. Dans la Console, créer une clé API (API keys). Ne la colle jamais dans une conversation.
  3. Dans un terminal Windows : `setx ANTHROPIC_API_KEY "la-clé"`, puis relancer Maya.
  4. Le paquet `anthropic` pour Maya, installé à côté de Maya (il survit aux mises à jour de PLASMA) : `"C:\Program Files\Autodesk\Maya2027\bin\mayapy.exe" -m pip install --target "%USERPROFILE%\.plasma_dessin\vendor" anthropic`.
- Les erreurs sont dites dans la palette : paquet absent, pas de clé, clé refusée, plus de crédit ce mois-ci, pas de réseau.
- 422 tests (les requêtes sont testées avec un faux client, sans réseau).


# Avant : v0.35.3

Fait en v0.35.3 (essai de la 0.35.2 dans Maya : extension Maj et anneau dans le vide corrigés, mais anneau de jonction toujours invisible après W) :
- Après W, les anneaux du Tube Path (début, fin, jonction en turquoise) sont dessinés par-dessus le scan, comme en édition. La poignée du bidon est un ovale plus large que le tube rond : les anneaux restaient cachés dedans.
- Rappel : un anneau tiré dans le vide part tout droit dans l'axe du tube (il ne monte pas vers le curseur).


# Avant : v0.35.2

Fait en v0.35.2 (essai de la 0.35.1 dans Maya) :
- **Extension Maj et anneau tiré dans le vide** : ils restaient bloqués (extension à 0,56 cm de la jonction, anneau revenu au bout lu). Cause : Maya ne donne pas de place à l'écran pour un point hors de la vue, et la recherche de la partie droite au-delà du bout partait de très loin. Elle échantillonne maintenant la droite et ignore ces points. Hors Maya, avec une vue coupée comme dans Maya : extension de x 7,5 à x 10,5, anneau tiré dans le vide jusqu'au curseur (x 16,5).
- **Après W**, l'anneau de jonction reste affiché en turquoise sur le tube, un peu hors de la paroi (il passait sous le scan là où le tube s'élargit). Les anneaux de début et de fin aussi.
- 413 tests.


# Avant : v0.35.1

Fait en v0.35.1 (Romain, 6 déc 2026 18 h 38 : « si on crée un nouvel anneau il faut que l'ancien reste visible et editable la ou il était dans le tube » ; essai de la 0.35.0 dans Maya) :
- **Anneaux toujours visibles** : en édition, les anneaux de début, de fin et de jonction sont dessinés en entier par-dessus le scan (avant, le tube ayant le rayon du scan, ils passaient dessous). L'anneau de jonction est turquoise, comme sa pastille ; il se glisse le long du tube et Maj + glisser son cercle change son rayon. Après W, il reste affiché sur le tube avec son point.
- **Anneau tiré dans le vide** : il ne recule plus le long du tube (essai : saut à x −0,4 et partie lue coupée de 19,5 à 5,2 cm). Il quitte la partie lue une fois par glissé, puis va tout droit.
- **Ctrl+Z / Ctrl+Y** rendent aussi la partie lue sur le scan, et la touche Ctrl+Y (ou Ctrl+Maj+Z) refait en édition du tube.
- **Extension Maj** : elle va aussi loin que le curseur (avant : bornée à 1,75 fois la partie lue). Tirée depuis un anneau placé dans la partie lue, elle coupe la lecture au-delà et part tout droit, à la profondeur où on la tire (elle ne suit plus la barre qui tourne vers l'arrière), avec un raccord arrondi sur 3 rayons.
- **Ctrl + glisser** : plus de maillage construit pendant le glissé (0,16 s → 0,01 s par mouvement). Le message du Fill donne le vrai nombre de quads autour.
- Hors Maya, sur le jerrycan : extension Maj depuis x 8 jusqu'à x 11,5, anneau de fin ×0,6, Fill 800 quads 84-97°. 412 tests.


# Avant : v0.35.0

Fait en v0.35.0 (Romain, 6 déc 2026 18 h 25 : « Avec shift on peut faire une nouvelle extension dans la continuité, avec un nouvel anneau qu'on peut scale [en rayon] avec Shift + drag. CTRL + Drag change la segmentation de tout le mesh ») :
- **Maj + glisser l'anneau de début ou de fin** : une nouvelle extension dans la continuité. L'ancien anneau reste en place (anneau de jonction) et un nouvel anneau part au bout, tout droit dans la tangente du tube (pas de lecture du scan pendant ce geste). Un Maj+clic sans glisser ne laisse aucun anneau en trop.
- **Maj + glisser le cercle d'un anneau** (début, fin ou jonction) : change le rayon de cet anneau. Entre deux anneaux de rayons différents, le tube passe en cône. Rayon gardé à la sauvegarde.
- **Ctrl + glisser n'importe où** : segmentation de tout le maillage. Gauche / droite = nombre de quads autour (2 de plus tous les 25 px, 4 à 64), haut / bas = longueur des quads le long du tube. L'aperçu montre les lignes du futur maillage pendant le glissé.
- Ctrl+Z / Ctrl+Y annulent chacun de ces gestes.
- **Anneau de fin bloqué (essai 0.34.0)** : quand le scan ne se lit plus au bout (raccord des trois barres), l'anneau tiré quitte la partie lue là où sa tangente vise le curseur, puis va tout droit. Il ne reste plus collé à la jonction.
- Hors Maya, sur le jerrycan : anneaux tirés (montant gauche suivi, droite tout droit jusqu'à x 12), extension à Maj avec anneau de fin à ×0,55, segmentation 20 autour ; Fill 83,6-96,6°. 407 tests.
- Rappel : le rayon du Fill (1,229 pour 1,13 lu) inclut le décalage de 0,1 du dessin au-dessus du scan.


# Avant : v0.34.0

Fait en v0.34.0 (Romain, 6 déc 2026 18 h : « il faut surtout que l'utilisateur puisse prendre les anneaux de départ et de fin et les faire tirer [...] ça puisse s'adapter au scan, tout en maintenant une forme cylindrique [...] un tube parfaitement avec le même rayon tout du long ») :
- **Tube rond, un seul rayon** : le Tube Path est un vrai cylindre, un rayon (la moyenne lue) du début à la fin. Il ne suit plus les ovales ni les renflements du scan (finis les 1,5 cm au bout droit).
- **Tirer un anneau** (Edit, anneau blanc de début ou de fin) : au-delà de la partie lue, le scan est lu plus loin dans ce sens pendant le glissé (coude, montant ouvert d'un côté compris). Là où ce n'est plus un tube, le tube continue tout droit, dans sa propre tangente (pas de cassure). Hors Maya, sur le jerrycan : tube posé sur la barre, deux anneaux tirés jusqu'au montant gauche et au raccord droit, 20,5 cm, 0,1 s au pire par mouvement de souris.
- **Coudes** : le centre du tube est une courbe lisse, les anneaux sont resserrés dans les virages (12° au plus par rangée) et un virage plus serré que le tube ne le permet est adouci. Fill : 83-97° sur 30 clics de la poignée (avant : 58-125° pour certains dans Maya).


# Avant : v0.33.2

Fait en v0.33.2 (essai 0.33.1 dans Maya : montant suivi pour 3 clics sur 6, clic x 0 à 10-163°) :
- Le montant de la poignée est ouvert d'un côté (il se fond dans le corps) : aucune coupe fermée n'y est ronde, et le suivi pas à pas le trouvait ou non selon l'endroit exact du clic. Il est maintenant cherché comme tel : des coupes ouvertes d'un côté, tournées de 15 à 90° depuis la barre, gardées seulement si trois coupes alignées le confirment. Le montant est lu jusqu'au corps, puis relié à la barre par un arc lisse.
- Une coupe fermée qui n'est ni ronde ni de la forme du tube n'est plus prise (c'étaient les coupes fausses du coude, à l'origine des anneaux croisés).
- Hors Maya, 38 clics sur la barre (x −4 à +5, quatre hauteurs) : le même tube à chaque fois, 19,2-20,4 cm, montant jusqu'à y 39,8-40,7, angles du Fill 75-108° (avant : 15 clics mauvais sur 38). Lecture en 0,7-1,1 s.
- Le bout droit suit maintenant le départ de la barre qui repart vers l'arrière, à la jonction (x 9,1-9,6).


# Avant : v0.33.1

Fait en v0.33.1 (retours de l'essai 0.33.0 dans Maya, suite de « Essaie de continuer la longueur du tube ») :
- Le coude et le montant gauche de la poignée sont suivis quel que soit le clic. Hors Maya, six clics sur la barre (x −4 à +5) : le tube descend jusqu'à y 39,4-41,2 (le bidon est à ~39). Le coude choisi est le plus tourné qui tombe sur une coupe ronde. Les bouts sont jugés sur leur vraie forme : le montant, plus rond que la barre, n'est plus rogné.
- Le bout droit s'arrête avant la jonction des trois barres, là où le tube enfle (rayon > 1,15 × le sien). C'était la cause de la marche vue au prolongement (bout de 1,4 au lieu de 1,13) et des angles 36-140° du Fill.
- Les coupes ouvertes d'un côté ne tournent plus (35° au plus) et ne vont pas plus loin que 4 rayons : le tube ne part plus le long de la plaque vers la barre suivante.
- Hors Maya : 560 à 688 quads selon le clic, angles 81-101° partout ; prolongé de 3 cm, 83-98°.
- Limite : le bout droit s'arrête 2 cm plus ou moins loin selon le clic (x 7,0 à 9,0) ; glisser la coupe de fin pour l'ajuster.


# Avant : v0.33.0

Fait en v0.33.0 (Romain, 6 déc 2026 17 h 14 : « Essaie de continuer la longueur du tube ») :
- Le Tube Path suit maintenant les coudes serrés et les morceaux ouverts d'un côté. Aux bouts de la poignée du bidon, les trois barres se rejoignent, et la coupe n'y est plus un rond fermé : le mur qui reste est ajusté par un cercle, et la forme du tube est gardée. Un coude où aucune coupe n'est ronde est franchi d'un saut (arc de 45 à 90°), puis rempli de coupes. Hors Maya, sur la poignée avant : 44 coupes, 21,2 cm, du montant gauche jusqu'au raccord droit (12,3 cm en 0.32). Le Fill fait 768 quads, angles 79-102°. La longueur lue dépend encore de l'endroit du clic (15 à 21 cm selon les clics essayés).
- En édition, les coupes de début / fin peuvent dépasser la partie lue : le tube continue tout droit dans l'axe de son bout. Le message donne la longueur prolongée.
- Un bout de tube libre (qui s'arrête dans le vide) ne garde que les coupes dont la paroi tombe sur le scan.


# Avant : v0.32.2

Fait en v0.32.2 (retours de l'essai 0.32.1) :
- Bande du Bevel Path : un arc régulier plus large que l'arrondi du scan passait dessous. Chaque sommet est maintenant poussé au-dessus du scan, de la profondeur où il était, lissée sur les colonnes voisines pour éviter les creux des facettes. Hors Maya, avec les lignes de plan rentrées de 1,2 cm : 60 sommets sur 1 050 sous le scan au lieu de 721, angles inchangés (79-103°).
- Aperçu en édition : les bords rouges / jaunes sont dessinés un peu au-dessus du scan. Un bord à fleur de la face était caché par lui, ce qui donnait les morceaux manquants et les virages seuls.


# Avant : v0.32.1

Fait en v0.32.1 (retours de l'essai 0.32.0) :
- Bevel Path : quand les lignes de plan sont rentrées, le bord intérieur des virages restait sous la face (0,6 cm), d'où des lignes rouges qui ne rejoignaient plus les jaunes et une bande à moitié cachée. La coupe tourne maintenant avec le virage : le bord reste à 0,15 cm de la face au pire (hors Maya, lignes rentrées de 1,2 cm).
- Tube Path : Ctrl+Z au clavier pendant l'édition annule le dernier geste (poignées début / fin, rayon), au lieu de partir dans l'annulation de Maya.


# Avant : v0.32.0

Fait en v0.32.0 (Romain, 6 déc 2026 16 h 20 : « Pour les cylindre il faut un composant aussi [...] un click et détection autant avec des coupe end start qu'on peut ajuster », choix « Clic + détection ») : outil **Tube Path** (dernier bouton de DRAW LINES).
- **Clic** sur un tube du scan (poignée, durite, barreau) : l'axe et le rayon sont lus sous le curseur, puis le tube est suivi dans les deux sens, une coupe en travers à chaque pas, jusqu'à ce qu'il ne soit plus un tube (il rejoint le corps, s'élargit ou n'est plus rond). Les coupes gardent la forme lue (rond ou ovale). **Glisser** le long du tube : seul ce morceau est gardé.
- Affiché : l'axe, quatre lignes le long de la paroi, un anneau blanc à la coupe de début et à celle de fin.
- **Edit** : glisser les poignées de début / fin le long du tube (la partie lue mais pas gardée reste en gris), la poignée sable pour le rayon. Ctrl+Z annule un geste, W enregistre, Échap laisse comme avant.
- **QUAD MESH > Fill** avec le Tube Path sélectionné : un tube de quads entre les deux coupes, 4 × Rounding de la page BAKE autour (16 par défaut), quads carrés le long (ou Size). Ouvert aux deux bouts. Le maillage suit quand on modifie le Tube Path.
- Limites : un coude serré de la poignée arrête le suivi (le tube s'arrête avant le coude) ; pas encore de soudure au corps.

Retours de l'essai 0.31.0, corrigés en 0.32.0 :
- Une ligne de plan glissée suit maintenant sa face. Avant, elle glissait dans l'axe penché de la coupe et la bande montait hors de la face (z 9,3 pour 8,6), avec des quads à 62-130°. Hors Maya, la face rentrée de 0,65 cm sur tous les morceaux donne 81-101° et ne monte plus. Une ligne dont la face est vue de profil ne bouge pas, et le message le dit.
- Déplacer un coin ne change plus son rayon : les deux virages d'un morceau se partagent sa longueur, au lieu de la moitié chacun.
- En édition d'un Bevel Path ouvert, plus de trait pointillé du dernier point vers le curseur.
- Poignées plus lisibles : coupes = disques sable, lignes de plan = losanges bleus, sur un anneau sombre.


# Avant : v0.31.0

Fait en v0.31.0 (Romain, 6 déc 2026 16 h 20 : « Descendre les point de coupe, ajuster les ligne de plan, régler les radius etc… avec des handle viewport ») : un Bevel Path en édition (Edit, ou glisser du milieu sur un coin quand il est sélectionné) a ses poignées dans la vue.
- **Coins** (points de force) : on les glisse, et ils ne s'aimantent plus à la grille.
- **Coupes** (poignées sable, au début et à la fin de chaque virage) : on les glisse le long du chemin. Le virage commence et finit là, ce qui règle son rayon.
- **Lignes de plan** (poignées bleues, au milieu de chaque morceau droit, sur ses deux bords) : on les glisse en travers. Le bord de l'arrondi, là où la face plate s'arrête, bouge sur ce morceau, et les virages voisins font la transition. **Maj** : le même déplacement sur tous les morceaux.
- Pendant l'édition, le Bevel Path tel qu'il sera refait est affiché en 3D : droites en rouge, virages en jaune, coupes en blanc. W l'enregistre et son maillage suit.


# Avant : v0.30.4

Fait en v0.30.4 : quand le curseur quitte le scan, ou quand on change de projection, aucune accroche ne reste affichée. Avant, elles restaient autour de la dernière position du curseur sur le scan.


# Avant : v0.30.3

Fait en v0.30.3 (suite des points volants) : les points d'accroche des traits sont dessinés à travers le scan, y compris ceux de la face cachée. Seuls ceux à moins de 6 cm du curseur s'affichent, là où une accroche peut se faire.


# Avant : v0.30.2

Fait en v0.30.2 (Romain, 6 déc 2026 15 h 44 : « Il y a encore plein de points volants ») :
- Les points d'accroche d'un dessin fait sur un autre côté du scan (ou au sol) étaient replacés dans la vue courante le long de son axe, là où ils ne sont pas. Par exemple, une Draw Curve tracée au sol devenait une rangée de points à travers le bidon, et les coins d'un Bevel Path de face flottaient vus de côté. Seuls restent ceux qui retombent à leur vraie place, comme une arête vue des deux côtés.
- Les points de force d'un Bevel Path (coins, dans le vide à l'extérieur de chaque virage) ne s'affichent que quand il est sélectionné ou édité.
- Un point qui ne touche rien et n'a pas de voisin posé reste à mi-profondeur du scan, plus au sol (y = 0 en vue de dessus).
- Rouge et jaune du Bevel Path plus épais (peu lisibles en 0.30.1).


# Avant : v0.30.1

Fait en v0.30.1 (d'après l'essai de la 0.30.0 dans Maya) :
- **Points de force hors du scan attrapables** : 4 des 6 coins du Bevel Path du bidon tombent juste à côté de la silhouette du scan (le coin d'un arrondi est dans le vide). Le curseur à côté du scan, jusqu'à 30 % de sa taille, donne maintenant un point dans le plan du milieu du scan. Glisser un coin, Bevel point sur un coin ou un clic à côté d'un contour arrondi marchent.
- Édition d'un Bevel Path sans rien changer puis W : plus d'enregistrement ni de pas d'annulation (« Bevel Path unchanged »).
- Un Bevel Path en boucle est noté fermé dans ses données.
- Second clic d'un cercle, d'un arc, d'un bevel, d'un rectangle : « Circle ready: W to validate, Esc to cancel ».


# Avant : v0.30.0

Fait en v0.30.0 (Romain, 6 déc 2026 15 h 09) :
- **Bevel Path en lignes droites et virages** : l'arrondi lu sur le scan est réduit à ses **points de force**, les coins où ses morceaux droits se croisent, avec un rayon par coin. Ses deux bords sont ensuite refaits à partir d'eux : morceaux exactement droits (**rouge**) et virages en arc de cercle (**jaune**), sans les vagues du scan. Sur le bidon : 6 points de force au lieu de 311 coupes, bande de 1 332 quads à 82-99° (avant : 73-106°). Écart au scan : médiane 0,03 cm, 95 % sous 0,14 cm, au pire 0,73 cm. Un arrondi qui tourne tout du long, sans morceau droit, reste tel qu'il a été lu.
- **Bevel Path éditable** par ses points de force : Edit, ou glisser du milieu sur un coin, déplace le coin. Bevel point sur un coin règle son rayon. W refait les deux bords et la bande, et son maillage suit. Un Bevel Path fait avant la 0.30 n'a pas de points de force : il faut recliquer l'arrondi.
- **Cercle / Arc sur scan et Flat plane** : quand rien de rond n'est sous le clic (face plate, plan net), le cercle part à la main depuis le clic, comme au sol. Le message garde la raison (« Circle by hand (...) »). Pareil pour le premier clic d'un Bevel.
- **Plan net affiché à l'échelle du scan** : le rectangle couvre toute l'emprise du scan, plus une marge, au lieu d'un carré autour du clic.
- **Plus de points dans le vide** : un plan net penché par rapport à l'axe envoyait les clics éloignés très loin en profondeur. Le plan s'arrête maintenant à la boîte du scan, plus 30 %. Au-delà, le point prend la profondeur de son voisin.
- D'après l'essai de la 0.29.0 : un glisser du milieu qui revient sur la même case de la grille n'enregistre plus rien (pas de pas d'annulation, message « Point not moved »). La fermeture d'une Draw Curve affiche « Draw Curve closed (N points) ».


# Avant : v0.29.0

Fait en v0.29.0 (Romain, 6 déc 2026 15 h 02) :
- **Ctrl+Z pendant le dessin** annule le dernier pas du dessin en cours : point posé, point ou poignée déplacé, trait à main levée ou sa continuation, rayon. Jusqu'au premier point, puis le dessin disparaît. Sans dessin en cours, Ctrl+Z reste celui de Maya.
- **Bouton du milieu** :
  - glisser sur un point du dessin en cours le déplace ;
  - glisser sur un point d'un trait **déjà validé** le déplace aussi. Le trait est enregistré au relâché et son maillage suit (Ctrl+Z de Maya annule). Ça marche quel que soit l'outil, **et l'outil éteint** (page QUAD MESH ou BAKE) : un clic du milieu ailleurs que sur un trait reste celui de Maya. Sur un scan, le côté du trait revient tout seul quand Auto est coché.
  - **glisser ailleurs pendant un Bevel ou un rectangle** règle le rayon : à droite plus rond, à gauche moins (jusqu'au coin vif).
  - Maj + milieu règle toujours les segments, Alt + milieu reste la caméra.
- **Traits 30 % plus fins** (traits validés, trait en cours, main levée, Classic).


# Avant : v0.28.1

Fait en v0.28.1 (d'après l'essai de la 0.28.0 dans Maya) :
- **Fill d'une Draw Curve** : le bord du maillage garde au moins autant de points que la courbe tracée. Avant, il en gardait 22 pour une courbe de 41 et coupait la courbe par endroits. Sur la courbe de l'essai, l'angle minimum passe de 21° à 64° au sol (236 quads) et à 59° pour la même courbe sur la face avant, vue à plat.
- **Draw Curve, plus de crochet** : une poignée tirée sur un point voisin d'un morceau droit garde sa longueur mais se couche le long du morceau droit. La courbe le rejoint sans cassure.
- Messages : « Draw Curve: N points » pendant la pose. Freehand avec Auto Path : « N points, M control points between the two ends » (avant, seuls ceux du milieu étaient comptés).


# Avant : v0.28.0

Fait en v0.28.0 (suite de la liste de Romain, 6 déc 2026 13 h 48) :
- **Freehand plus simple** : par défaut le trait reste tel qu'on l'a dessiné, un point tous les 16 pixels environ, chaque point déplaçable. La case **Auto Path** (rangée Stroke, visible avec Freehand) remet la vectorisation d'avant, qui devine une courbe propre avec peu de points.
  - **Ctrl + clic** sur un point : il est supprimé (sur un bout, le point voisin devient le bout).
  - **Maj + glisser** depuis un point : le tracé continue depuis ce point avec de nouveaux points ; ce qui venait après lui est redessiné. Maj + glisser ailleurs part du bout le plus proche ; depuis le premier point, le trait est retourné et continue par là. Un glissé trop court laisse le trait comme il était.
- **Nouvel outil Draw Curve** (après Polyline) : on clique les points, la ligne passe par eux en courbe lisse.
  - Cliquer-glisser sur un nouveau point tire ses poignées : la forme de la courbe à cet endroit.
  - **Maj + clic** : le morceau jusqu'à ce point est droit. À côté d'un morceau droit, la courbe part dans son prolongement, sans cassure.
  - Les **poignées sable** (traits en pointillés) corrigent la courbe après coup ; on glisse aussi les points. Ctrl + clic sur un point le supprime, sur une poignée la remet en automatique.
  - Clic sur le premier point : fermé. Maj + glisser avec le bouton du milieu : segments par morceau de courbe. Backspace retire le dernier point. W valide, le dessin s'édite ensuite comme les autres (Edit selected drawing).
  - Pour le Fill, les points cliqués sont des sommets du maillage (avec Respect segments, tous les segments).
- **Palette moins large** : la rangée Snap faisait déborder la page DRAW LINES dans Maya (vu par l'essai de la 0.27.0). Elle devient « Snap to [Grid] [pas] [Lines] », avec des infobulles qui disent ce que font les cases.
- Le message « Tool active: scan ... taken again » s'affiche quand le scan de la scène est repris au démarrage de l'outil.
- Le réglage Height de la palette ne cache plus la méthode height() de Qt.
- Pas vu dans Maya au moment d'écrire ces lignes.


# Avant : v0.27.0

Fait en v0.27.0 (Romain, 6 déc 2026 13 h 48, sa liste sur le scan) :
- **Import ScanTest** : le scan s'importe en mode « add » du FBX, dans un namespace à part puis remis à la racine, et le nœud est retrouvé après coup. Avant, un nom déjà pris dans la scène (pCube1, un ancien metal_jerrycan) faisait dire « holds no mesh ».
- **Scan mémorisé** : le scan choisi est gardé dans la scène (fileInfo `plasmaScan`) et repris quand l'outil démarre sans scan. Il est **désélectionné** une fois pris, pour ne pas gêner le dessin.
- **Côté du scan automatique** (case **Auto** à droite de Side, cochée par défaut) : chaque nouveau dessin sur le scan prend le côté de la surface sous le curseur (la face avant : Front, le dessus : Top...). Le trait tombe là où on le dessine, depuis n'importe quelle vue, comme sur le Ground. Avant, avec Side sur Top, un Freehand sur la face avant tombait à la verticale. Choisir un côté à la main dans la liste décoche Auto. Un trait qui passe d'un côté à l'autre (sur l'arrondi) garde le côté du premier clic.
- **Segment retiré** de la palette : Polyline fait la même chose (deux clics, ou cliquer-glisser). Les anciens segments s'ouvrent et s'éditent toujours. Outil par défaut : Polyline.
- **Snap** : « Grid » devient « To grid » et « Points » devient « To line points », avec des infobulles qui disent ce qu'elles font.
- **Onglet QUAD MESH ou BAKE** : passer sur l'un d'eux éteint le mode Draw. Un dessin en cours est d'abord validé (comme W) ; s'il ne peut pas l'être, on reste sur DRAW LINES avec la raison. Avant, la palette revenait toute seule sur DRAW LINES tant que Draw était allumé.
- Pas vu dans Maya au moment d'écrire ces lignes. Prochaine version : Freehand plus simple (option Auto Path, Ctrl supprime un point, Maj reprend un point) et un outil Draw Curve (courbes, Maj = ligne droite, poignées orange).


# Avant : v0.26.0

Fait en v0.26.0 (Romain, 6 déc 2026 13 h 23 : « il faut des "Bevel Path", que l'utilisateur peut cliquer ou glisser directement pour identifier comme ça les courbures ») :
- **Outil Bevel Path** (page DRAW LINES, dernier bouton des outils, sur un scan) : un clic sur un arrondi du scan lit ses deux bords, là où la courbure commence et où elle finit, tout le long de l'arrondi (`core/bevel_path.py`).
  - Au point cliqué, la direction en travers est celle où le scan tourne le plus (12 coupes courtes). Une coupe en travers (rayons courts, même code hors Maya et dans Maya) donne l'angle tourné ; l'arrondi qui contient le clic donne les deux bords, relus sur le profil brut (le dernier point encore au niveau du plat de chaque côté).
  - On avance le long de l'arrondi (à peu près la taille d'un quad), on refait la coupe, et ainsi de suite dans les deux sens, jusqu'à ce que l'arrondi disparaisse ou que la boucle se ferme. Un coin vif du chemin (coin rentrant de la face) est cherché sur les côtés ; un objet posé sur l'arrondi (pied de bec) est enjambé, jusqu'à 16 pas.
  - L'arrondi peut changer doucement (88° sur les flancs du bidon, 45° sous le bec) : c'est le même bord.
  - Les bords sont lissés (un scan léger a des facettes : le bord lu saute d'une facette à l'autre) puis recollés au scan.
  - **Traits en travers** : là où le chemin commence et finit de tourner un coin, comme sur le dessin de Romain.
  - **Glisser** le long de l'arrondi : seul ce morceau est gardé, entre les deux bouts du glissé.
  - Le dessin s'affiche en deux traits (les deux bords) et les traits en travers. Ses points d'accroche sont le bord côté face aux traits en travers. Il ne s'édite pas : on reclique, Suppr l'enlève.
- **Fill d'un Bevel Path** (QUAD MESH > Fill, Bevel Path seul sélectionné) : les quads de l'arrondi, comme un bevel : Rounding (page BAKE) segments pour 90°, des quads à peu près carrés le long (ou Size), une colonne sur chaque trait en travers. Chaque rangée en travers est un arc tangent aux deux faces (Bézier rationnelle, un arc de cercle quand l'arrondi est symétrique) partagé à longueurs égales ; si cet arc ne se construit pas, la coupe du scan sert. Maillage lié à son Bevel Path (Update, état périmé), rangé dans son container.
- Un Bevel Path et d'autres traits sélectionnés ensemble : refusé, le message dit de les remplir séparément.
- Banc `tests/banc_bevel_path.py` (hors Maya, planches `essais_hors_maya/bevel_path_v0260/`) : un clic sur l'arrondi du flanc gauche du bidon fait le tour de la face en 0,8 s, boucle fermée de 143 cm, arrondi de 88° sur 1,55 cm, 10 traits en travers ; Fill : 1 340 quads (335 colonnes x 4), angles de 73° à 106°, à 0,008 cm du scan en médiane, 0,08 au pire.
- **Thickness : colonnes contournées** (`section.place_rows` rend aussi si la coupe est régulière) : une coupe qui passe sur autre chose (le pied de la poignée, le bec : un repère du plan sans réponse, ou une rotation de plus de 30° que le plan ne prévoit pas) n'est plus suivie, sa colonne est posée entre ses voisines régulières. Le message de Thickness compte ces colonnes.
- Pas vu dans Maya au moment d'écrire ces lignes. Pas encore : raccorder la bande du Bevel Path au maillage de la face (mêmes sommets sur le bord) ; un Bevel Path qui sert de repère à Thickness.


# Avant : v0.25.0
Fait en v0.25.0 (Romain, 6 déc 2026 12 h 50 : « Il te manque de mettre des bevel vertex dans les angles pour épouser les arrondis dans les coins. Se posera ensuite le souci de comment on retopo le gros bevel ? Il va falloir développer un outil pour ça [...] Aussi aide-toi d'analyse IA pour driver l'outil ») :
- **Les points des bevels restent des sommets du maillage** (`core/lignes.py`, `kept_points`). Avant, le Fill qui suit les traits rééchantillonnait chaque trait : un contour aux coins arrondis était coupé en ligne droite d'un coin de patch à l'autre. Maintenant tous les points d'une polyligne, d'un rectangle ou d'un path, et les sommets de leurs bevels, sont gardés ; avec Respect segments, les segments d'un cercle, d'un arc ou d'un Bevel aussi. Un trait à main levée ou Classic n'en garde aucun (ses points ne sont que des échantillons).
  - Un coude au milieu d'un trait est un sommet, pas un endroit où Support pose des arêtes de maintien.
- **Thickness sur un scan : les rangées de la bande suivent la forme du scan** (`core/section.py`). Avant, les rangées entre deux contours étaient à intervalle égal : aucune arête au début ni à la fin de l'arrondi. Maintenant, sous chaque colonne de la bande, la coupe du scan est lue d'un bord à l'autre (des rayons courts, le même code hors Maya et dans Maya) et l'angle dont elle tourne dit où sont les arrondis et les arêtes vives :
  - une rangée au début et à la fin de chaque arrondi, ses segments entre les deux ; un arrondi qui commence sur le bord du maillage commence à ce bord (pas de rangée en double) ;
  - une rangée sur chaque arête vive ;
  - les parties plates partagées à la taille des quads du bord (ou d'après Height quand il n'est pas sur Auto : c'est alors le nombre total de quads dans la hauteur) ;
  - chaque colonne se cale sur ses propres arrondis quand ils répondent à ceux de la coupe médiane, sinon elle garde la même proportion ; une colonne dont la coupe ne rejoint pas l'autre bord est posée entre ses voisines.
- **Rounding** (page BAKE, sous Height) : segments d'un arrondi de 90° de la bande, 4 par défaut. Tous les arrondis d'une bande ont des segments de même longueur : c'est le plus large qui en reçoit ce nombre, un arrondi plus serré en reçoit moins. Off : rangées à intervalle égal, comme avant.
- Le message de Thickness le dit : « 1 join (68 x 22): 2632 quads in all, closed, watertight mesh, rows on the scan's shape (5 roundings, 0 sharp edges) ».
- **Lecture du scan pour poser les traits** (bidon) : sur la carte des pentes de la face, le bord de la partie plate (pente < 10°) est un polygone à 6 côtés dont 4 coins sont arrondis, rayons 3.1 à 3.95 cm ; ce polygone aux coins en bevel suit le bord lu à 0.2 cm près. Les traits du banc en viennent : contour à 4 segments par coin, cadre guide dans la rainure, un trait par bras jusqu'au contour, un trait du coin rentrant du haut au coin du cadre (sans lui la « tour » de droite est une région à 3 côtés pincée à 12°).
- Banc `tests/banc_jerrycan.py` (hors Maya, mêmes calculs que Fill et Thickness, planches `essais_hors_maya/jerrycan_v0250/`) : face 568 quads en 6 patchs, angles à partir de 29°, écart au scan 0.08 cm au 95e centile ; bande 68 x 22 (arrondi de 88° en 4 segments, flanc, rainure centrale du flanc, arrondi) ; corps fermé de 2 632 quads, angles de 30° à 152°. Sommets de la bande à 0.100 cm du scan (offset demandé 0.1), 0.101 au 95e centile.
- **Ce qui ne va pas encore** : le dessus. Sous le bec, 2 coupes sur 68 ne rejoignent pas l'autre bord et leurs colonnes flottent (jusqu'à 1.7 cm du scan) ; la bande enjambe le pied de la poignée (0.8 cm). Il faut des traits en vue de dessus pour cette zone. Pas vu dans Maya au moment d'écrire ces lignes.
- Pas encore : un clic hors du scan est ignoré (un coin vif à arrondir tombe souvent dans le vide : on ne peut alors pas se servir de Bevel point, il faut poser les points de l'arc un par un) ; Bevel point attrape un dessin d'une autre projection vu à travers le scan.


# Avant : v0.24.0
Fait en v0.24.0 (Romain, 6 déc 2026 12 h 02 : « retrouver un scan type hard surface [...] tester drivé par IA de dessiner quelques lignes et faire le travail de retopo avec notre outil », puis 12 h 36 : « Tu mettras un bouton dans le script "Import ScanTest" qui l'importe directement. Fais tout le nécessaire, ajout d'outils, modification algorithme etc pour le réussir ») :
- **Import ScanTest** (page DRAW LINES, section Support) : importe le scan de test livré avec l'outil (`plasma_dessin/scans/metal_jerrycan_1k.fbx`, « Metal Jerrycan », Poly Haven, Sean Buckley, CC0), le triangule, le nomme `scan_jerrycan`, le prend comme scan vu de face (+Z). Déjà dans la scène : il est repris comme scan, rien n'est importé deux fois. Demande le plug-in FBX de Maya (fbxmaya).
- **Les traits dessinés à l'intérieur d'une forme sont des arêtes du maillage** (`core/lignes.py`). Avant, ils étaient ignorés : sur le bidon, le maillage ne suivait pas les rainures. Maintenant le contour et les traits intérieurs découpent la face en patchs à 4 côtés, remplis en grille ; deux patchs voisins ont les mêmes points sur leur trait commun (un seul maillage soudé).
  - Un bout de trait posé sur un autre s'y accroche (3 % de la taille) ; un bout qui s'arrête avant est prolongé tout droit jusqu'au trait visé (25 % de la taille au plus) ; un trait qui ne rejoint rien est laissé de côté, le message le dit.
  - Une forme fermée tracée **en guide (G)** est une boucle d'arêtes, remplie des deux côtés (le cadre du bidon) ; une forme fermée normale reste un trou, comme avant. Une boucle seule dans une face : 4 traits de coin à coin sont ajoutés par le calcul.
  - Une région qui n'a pas 4 coins, ou des traits qui ne peuvent pas s'accorder sur leurs segments (un trait coudé juste avant d'en rejoindre un autre) : le Fill habituel répond, et le message dit pourquoi les traits n'ont pas été suivis.
  - Un seul guide entre un contour et son trou reste traité comme avant (le maillage en rayons le suit).
- **Support** (page QUAD MESH) : une arête de maintien de chaque côté des traits intérieurs, à cette distance. Pour une rainure ou une nervure : sa demi-largeur, le trait sur son milieu. Off par défaut.
- **Size** (page QUAD MESH) : longueur voulue d'un côté de quad. Auto : un dixième de la forme.
- Update garde les réglages Support et Size de chaque maillage.
- **Fill refusé : plus de container vide.** Le container créé pour ce Fill est repris, les traits reviennent où ils étaient.
- **Fill refait au lieu d'un 2e maillage** : des traits d'un container sélectionnés avec des traits libres → les traits libres rejoignent ce container et son maillage est refait (avant : un 2e container et un 2e maillage par-dessus). Des traits de plusieurs containers : refus, avec le message.
- Essai sur le bidon, hors Maya, sur le vrai relief (6 traits : contour, milieu de la rainure du cadre en guide, 4 rainures en X ; Support 0.6) : 5 patchs, 480 quads, rainures suivies, écart au scan 0.1 au 95e centile.
- Pas encore : régions à 3, 5 ou 6 côtés (coins pincés quand une rainure rejoint un coin de biais), flancs et dos du bidon dans le même maillage.


# Avant : v0.23.1

Fait en v0.23.1 (essai de la 0.23.0 dans un Maya de test, 6 déc 2026) :
- **Traits qui ne se rejoignent plus** (un profil monté de 0.5 après le Fill : ses bouts flottent au-dessus du contour, son sommet n'est plus à la hauteur du profil de côté qu'il croise) : la surface se creusait au croisement en passant par les deux hauteurs à la fois. Maintenant, là où deux traits ne s'accordent pas, l'un l'emporte et l'autre lui laisse la place autour du point de rencontre : **le contour (et les trous) d'abord, puis le trait modifié en dernier**. La surface reste lisse et passe exactement par le trait qui l'emporte (profil monté : sommet à 2.5).
- Chaque dessin garde l'heure de sa dernière modification (création, Edit puis W, déplacement) ; un Edit validé sans rien changer ne la change pas.
- Le message du Fill le dit : « 3 places where lines do not meet (up to 0.5 apart): the surface follows the outline, then the line changed last ».
- **Le matériau reste** sur un maillage refait (Update, Auto update) : c'est un nouveau nœud au même nom, il reprend le matériau de l'ancien (un seul matériau pour tout l'objet si l'ancien en avait plusieurs par faces).
- L'essai Maya `essai_air` fait Ctrl+Z juste après le Fill (un changement de sélection entre les deux est aussi un pas d'annulation de Maya : c'est lui qui était annulé) et vérifie le matériau.
- Banc : 9e cas « Profil de face monté de 0.5 », planche `essais_hors_maya/traits_air_v0231/`.


# Avant : v0.23.0

Fait en v0.23.0 (Romain, 6 déc 2026 : « Il faut maintenant travailler sur du non planar », choix « Traits dans l'air, sans scan ») :
- **Dessiner sur des plans dans l'air** : sans scan, la page DRAW LINES a une rangée **Plane** : Top (sol, Y), Front (Z) ou Side (X), sa hauteur, et **Mid** qui pose le plan au milieu des traits sélectionnés. Les outils dessinent sur ce plan (une grille montre où il est). Top à 0 = le sol, comme avant.
- **Fill 3D entre les traits** : un contour au sol et un ou plusieurs profils dessinés sur d'autres plans (profil de face, profil de côté, arcs, profil en S) : le Fill tend une surface de quads qui passe exactement par tous les traits (`core/air.py`). Le découpage en quads est celui du Fill habituel, fait sur la vue de dessus (ou du plan qui voit le plus de surface) ; les hauteurs viennent d'une surface lisse (plaque mince) qui passe par les traits, les bords tombent exactement sur leurs traits.
  - Deux profils qui se croisent, sans contour : le contour est pris autour d'eux.
  - Un trou (cercle au sol) reste un trou. Les traits seulement au sol donnent le même maillage plat qu'avant.
  - Un profil seul, sans rien qui donne un contour : refus.
- **Edit** d'un trait dans l'air remet son plan ; **déplacer** un trait dans l'air (Move de Maya) déplace aussi son plan, le trait n'est pas reposé sur le support courant.
- Un trait ouvert qui ne fait que toucher le bord d'une forme fermée n'est plus pris pour un bord en plus.
- Banc hors Maya : `python tests/banc_traits_air.py . <dossier>` (8 cas), planche `essais_hors_maya/traits_air_v0230/`. Essai pour un Maya de test : `plasma_dessin.maya_tool.essai_air.run(out_dir)`.
- Limites : la surface est une hauteur au-dessus d'un plan de base, donc pas de repli au-delà de 90° (pas de tube, pas de surplomb). Pas encore le patch de Coons à 4 bords très courbés, ni le Fill qui suit un scan courbe.


# Avant : v0.22.0

Fait en v0.22.0 (Romain, 6 déc 2026 : « Il ne doit pas y avoir nécessité que les path soient fermés, c'est l'algo qui ferme "fictivement" s'il a besoin [...] On peut donc avoir plein de draw non connectés et ça peut quand même fill ») :
- **Fill sur des traits ouverts et non connectés** : segments, main levée, arcs, polylignes, chemins ouverts n'ont plus besoin d'être fermés ni de se toucher. Le Fill calcule à chaque fois un contour fermé « fictif », jamais dessiné dans la scène (`core/fermeture.py`) :
  - les croisements entre traits sont trouvés, un bout qui dépasse d'un croisement est coupé (un #, un triangle aux traits qui se croisent) ;
  - un bout posé sur un autre trait s'y accroche ; un bout droit qui s'arrête un peu avant un autre trait est prolongé jusqu'à lui ;
  - les bouts restés libres sont reliés deux à deux, les plus proches d'abord : en coin vif quand deux traits droits pointent vers le même coin, sinon par un segment droit (bouts d'arcs, U ouvert, arc seul fermé par sa corde).
- Les formes fermées restent des trous dans ce contour (un # avec un cercle dedans) ; un trait ouvert dessiné **à l'intérieur** d'une forme fermée n'est pas un bord et reste ignoré, comme avant. Les lignes guides restent des guides.
- Le message du Fill le dit : « 4 open lines closed by the fill (2 gaps bridged, 8 overshoots cut) ». Un trait seul qui n'entoure rien : refus, « draw the missing sides, or more lines ».
- La palette conseille **Fill** (et non plus Path) quand des traits PLASMA ouverts sont sélectionnés ; Path reste là pour les courbes Maya et pour qui veut un chemin dessiné.
- **Ctrl+Y après Ctrl+Z d'un Fill ou d'un déplacement faisait planter Maya** (essai du 6 déc dans un Maya de test, access violation dans redo) : la commande du Fill recréait un nouveau maillage au Ctrl+Y alors que la suite du même pas (nom, parent, couleur) visait l'ancien. Ctrl+Y fait maintenant revenir le même maillage.
- Banc hors Maya : `python tests/banc_traits_ouverts.py . <dossier>` (13 cas), planche `essais_hors_maya/traits_ouverts_v0220/`.
- Pas encore : les traits ouverts dessinés à l'intérieur comme guides du maillage (aujourd'hui ignorés).


# Avant : v0.21.1

Fait en v0.21.1 (Romain, 6 déc 2026 : « Possibilité de déplacer les Draw Curve ») :
- **Déplacer les traits avec l'outil Move de Maya** : un trait, plusieurs, ou un Path Container entier (PLASMA sur Off, ou l'outil Move choisi). Le translate des traits et des containers n'est plus verrouillé (rotate / scale le restent).
- Au relâché (événement DragRelease de Maya), le déplacement est écrit dans les données du trait, le translate revient à zéro, le trait est reposé sur son support (sol, scan, plan net) et ses maillages sont refaits une fois (Auto update). Le pas « move » de Maya est repris : **un seul Ctrl+Z** annule le tout, quand la sélection ne contient que des traits ou des containers.
- Un trait qui n'est pas sur le support courant (dessiné sur un autre scan ou sur le sol pendant qu'un scan est choisi) est déplacé tel quel, sans être reposé ; le message le dit.
- Une valeur tapée dans la Channel Box est écrite à la prochaine action PLASMA (Fill, Update, Bake, Path, Container, Edit).
- Pas encore : le maillage qui suit pendant le glissé (il suit au relâché).
- Essai pour un Maya de test : `plasma_dessin.maya_tool.essai_deplacer.run(out_dir)`.


# Avant : v0.21.0

Fait en v0.21.0 (Romain, 6 déc 2026 10 h 58 : « revoir toute l'UI, que les étapes soient mieux séparées et distinctes entre DRAW LINES, QUAD MESH (and Update It), BAKE ») :
- **Palette en 3 étapes**, une page chacune, choisies par les onglets du haut : **1 DRAW LINES** (Support, Tools, Lines : Path, Container), **2 QUAD MESH** (état des maillages, Fill, Update, Rings, Keep curve segments, Auto update), **3 BAKE** (Thickness avec son réglage Height, Straighten, Bake). Dessiner ou éditer montre DRAW LINES ; une sélection montre la page de l'action conseillée (rien de sélectionné : la page reste).
- **Maillage à jour ou périmé** : chaque Fill garde l'empreinte de ses traits. Un trait changé sans mise à jour (Auto update coupé, dessin glissé dans un autre container, dessin supprimé) : le maillage est « OUT OF DATE », l'onglet QUAD MESH affiche leur nombre en orange.
- **Update** : refait les maillages sélectionnés (ou ceux du container, ou ceux d'un trait sélectionné) depuis leurs traits, chacun avec ses propres réglages, même nom. Rien de sélectionné : tous les maillages périmés de la scène. Ctrl+Z annule.
- **Auto update** (coché par défaut, comme avant) : à l'enregistrement d'un trait (Edit puis W, Bevel point), ses maillages sont refaits tout seuls. Décoché : ils attendent Update.
- **Bake** : les maillages sélectionnés (rien de sélectionné : tous les maillages PLASMA affichés) copiés en UN maillage Maya final `plasma_bake_NN` à la racine, soudé là où deux Fill se touchent, sans lien aux traits ni couleur PLASMA. Les traits et les maillages vivants restent (cachés si « Hide the live meshes »). Ctrl+Z annule.
- Pas encore : mise à jour pendant le glissé d'un point, déplacement des traits (prochaine version).


# Avant : v0.20.6

Fait en v0.20.6 (Romain, 5 déc 2026 21 h 24 : « Est-ce qu'il sera possible de faire évoluer l'algorithme ? Ou qu'il soit aidé par IA ? » ; comparaison Algo contre IA sur 31 formes, `tests/banc_algo_vs_ia.py`) :
- **Fill par blocs en grille** (découpage de l'IA porté en règle, `core/blocks.py`) : un contour à angles droits (rectangle, carré tourné, L, U, T...) est coupé en grille par des droites qui passent par ses sommets ; chaque trou a sa cellule, remplie en 4 secteurs du trou vers les coins ; les autres cellules sont des grilles régulières. **Plusieurs trous** dans un même contour sont acceptés (avant : refus). Rectangle et L : quads à 90°. Un cercle en « Keep segments » fixe les segments de sa colonne et de sa rangée.
- Restent au Fill habituel : contours arrondis (bevel), étoiles, Classic, formes emboîtées, lignes guides. Le grand S reste refusé.
- Limite : deux trous côte à côte à des hauteurs différentes partagent une rangée de cellules, le plus petit est en haut ou en bas de sa cellule (quads en éventail).
- **Rings** : le message d'une forme seule comptait aussi le cœur (Rings à 2 affichait « 5 rings ») ; il dit maintenant « 2 rings around a 6x6 core ».
- **Installation** : le plug-in de l'aperçu n'est plus déchargé de force. Si des Fill de la séance sont encore dans l'historique d'annulation, il reste chargé (son nouveau dessin dans la vue arrive au prochain démarrage de Maya) ; plus d'avertissement « forced to unload ».


# Avant : v0.20.5

Fait en v0.20.5 (Romain, 5 déc 2026 21 h 22 : « Une forme seule, sans trou » en premier) :
- **Fill d'une forme seule** (étoile, rectangle, cercle, contour Classic, croix...) : un cœur de a x b quads est posé au centre, dans les axes de la forme (le plus long côté droit, sinon l'axe principal ; face au 1er point pour un cercle), le contour est relié à son bord par des anneaux, puis l'intérieur est relâché. Plusieurs formes seules sélectionnées : chacune la sienne, dans un seul maillage ; une forme seule à côté d'un contour troué aussi.
- Un cercle seul en « Keep segments » doit avoir un nombre pair de segments (le message le dit).
- Limites : une forme qui s'enroule (grand S) est refusée avec un message ; un L passe mais avec des quads biais au coin rentrant.


# Avant : v0.20.4

Fait en v0.20.4 (Romain, 5 déc 2026 21 h 15 : « une icône et couleur bleu pour les path car c'est du polygonal, pour différencier des traits ») :
- Les maillages faits par PLASMA (Fill, Thickness) sont en **bleu** : icône à quads bleus dans l'Outliner, nom en bleu dans l'Outliner, wireframe bleu dans la vue. Les maillages déjà en scène le prennent à l'ouverture de la palette.
- Banc `tests/banc_formes_difficiles.py` : 20 formes (étoiles, bevels, croix, grand S, U profond, bande 20:1, contours Classic, 3 niveaux, refus attendus) passées par le même calcul que le bouton Fill.


# Avant : v0.20.3

Corrigé en v0.20.3 (0.20.2 essayée dans le Maya de Romain, 5 déc 2026 20 h 45) :
- Le maillage du Fill d'un container restait à la racine : Maya rend le nom du maillage dans une liste, le rangement sous le container échouait (erreur dans le Script Editor). Il passe maintenant sous son container.
- Icône du container : carré sable plein avec un rectangle et un cercle sombres (le contour sable seul se lisait vert à 20 px).


# Avant : v0.20.2

Fait en v0.20.2 (Romain, 5 déc 2026 20 h 21 : « Et comment c'est dans l'Outliner ») :
- **Path Container** : icône à lui dans l'Outliner (boîte sable avec un rectangle et un cercle), distincte du dossier vert de PLASMA_lines. Les containers déjà en scène la prennent à l'ouverture de la palette.
- **Maillage du Fill d'un container** (choix de Romain, 20 h 42 : « Dans son container ») : rangé sous son container dans l'Outliner et nommé d'après lui (`plasma_container_01_mesh`). Masquer le container, ou PLASMA_lines, le masque aussi. Une mise à jour (Fill du container, dessin modifié) le refait au même endroit sous son nom actuel ; un maillage d'avant, à la racine, rejoint son container à sa prochaine mise à jour (il n'est pas renommé).


# Avant : v0.20.1

Corrigé en v0.20.1 (essai de la 0.20.0 dans le Maya de test, 5 déc 2026 20 h) :
- Outil Classic : poignées plus grosses (disque 7 px sur liseré 9 px, 9 / 11 px au survol, anneau du 1er point plus large) ; en 4K elles étaient à peine plus larges que le trait. Prise d'un point à 14 px (12 avant).
- Captures : la courbe Linear est cadrée (elle sortait de l'image) ; le contrôle des touches (Ctrl + Z, Ctrl + Maj + Z, Suppr, Ctrl + Y) passe par le filtre de touches de PLASMA sans QtTest (absent du PySide6 de Maya), sans bouger la souris.


# Avant : v0.20.0

Fait en v0.20.0 (Romain, 5 déc 2026 18 h 16 : « un mode pour scan où on peut poser simplement des points, draw, sans la détection automatique de trajectoire, un mode plus classique, on doit avoir le même feeling que le draw de SplitIt V2 ») :
- **Outil Classic** (1er bouton de Draw), d'après le dessin de SplitIt V2 lu sur le PC de Romain (son code n'a pas été copié) :
  - un clic pose un point **exactement sous le curseur** : un rayon depuis la caméra sur le scan (ou le plan net, ou le sol), sur n'importe quelle face, même vue de côté ; un clic à côté du scan ne fait rien ; rien ne suit la souris entre deux clics, le survol éclaire seulement le point le plus proche ;
  - la courbe **passe par les points** : Catmull-Rom (Curve) ou droites (Linear), recollée sur le scan entre les points ; une extrémité ou un coin vif part droit ;
  - glisser un point le fait glisser sur le scan ; **Ctrl + clic** insère un point dans la portion la plus proche ; **Shift + clic** sur un point : coin vif / lisse (Shift + clic à côté : nouveau point en coin vif) ; **clic sur le 1er point** (bougé de 5 px au plus, 3 points ou plus) ou **Entrée** ferme la boucle ; **Suppr / Retour arrière** enlève le point choisi (sinon le dernier) ;
  - **Ctrl + Z / Ctrl + Maj + Z / Ctrl + Y** : un pas par geste tant que le contour en a ; ensuite Ctrl + Z revient à l'undo de Maya. **Échap** vide le contour (Ctrl + Z le rend) ;
  - **W** (ou Entrée sur une boucle fermée) valide : un dessin PLASMA « Classic » (icône à coin carré), éditable de nouveau (Edit), utilisable par Path, Container et Fill comme les autres. Après une boucle fermée, cliquer à côté la valide et commence la suivante. Changer d'outil la valide aussi ;
  - affichage façon SplitIt : poignées de taille fixe en pixels (disque vert sur liseré sombre, blanches et plus grosses au survol, carrées pour un coin vif, anneau pêche autour du 1er point), toujours visibles ; le trait (vert, épaisseur 4) est caché derrière le scan mais poussé devant sa surface (pas de scintillement).
  - Palette : ligne « Mode » Curve / Linear ; Segments et Snap ne servent pas à cet outil (masqués).
- Limites : le remplissage (Fill) d'un contour Classic part de ses points relevés dans l'axe de projection courant (8 par portion en Curve, les points cliqués en Linear) : sur une face vue de côté par rapport à l'axe, mieux vaut changer d'axe avant le Fill. Pas d'accroche aux autres dessins dans cet outil (comme SplitIt).


# Avant : v0.19.5

Corrigé en v0.19.5 (captures de suivi de la 0.19.4, 5 déc 2026 19 h 20) :
- **Rectangle à plat sur une zone bombée** : seuls ses 4 coins étaient lus sur le scan pour poser son plan, le milieu de ses côtés passait dessous (et le bord du remplissage avec). Le scan est maintenant lu tout le long du contour (96 points répartis), le plan est posé au 95e centile de ces hauteurs.
- Captures de suivi cadrées : `maya_tool/captures.py` (`captures.run(out_dir)`), une vue serrée par nouveauté, les dessins des étapes précédentes cachés.


# Avant : v0.19.4

Corrigé en v0.19.4 (essais 0.19.2 et 0.19.3 dans le Maya de test, 5 déc 2026 vers 19 h) :
- **Plantage à la fermeture de Maya** revenu (banc et fermeture seule) : lecture à l'adresse 0 dans `shiboken6.abi3.dll`, tout à la fin du processus, quand shiboken parcourt les objets Qt encore enveloppés par Python (même signature qu'en 0.18.4-0.18.5). Quand Maya quitte (kMayaExiting), la palette (widget fait par Python dans le workspace control de Maya) est maintenant supprimée tant que Qt et Python sont là, son scriptJob tué et son minuteur arrêté ; puis un passage du ramasse-miettes libère les cycles qui tiennent encore des objets de Maya.
- L'aperçu VP2 ne garde plus le dernier dessin d'une image à l'autre (ses données VP2 ne contiennent plus rien) : l'aperçu est demandé au moment de dessiner.
- Diagnostic : avec `PLASMA_EXIT_DIAG=<fichier.json>` (posé par `bench.run` et `bench.quit_check`), les objets Qt encore enveloppés par Python avant / après ce nettoyage sont écrits dans ce fichier.


# Avant : v0.19.3

Fait en v0.19.3 (Romain, 5 déc 2026 18 h 16 : « grouper dans un Path Container un ensemble de Draw pour savoir ce qui doit être pris en compte dans un Fill ; sélectionner ce Path Container pour faire un Fill ; si déjà un path, ça l'update ») :
- **Path Container** : bouton « Container » (Selection) : les dessins sélectionnés passent sous un nouveau groupe `plasma_container_NN` dans `PLASMA_lines` (Outliner). Un container sélectionné avec des dessins : ils le rejoignent. On peut aussi glisser des dessins dans ou hors du container dans l'Outliner.
- **Fill** : container sélectionné → remplissage de ses dessins, exactement ; s'il a déjà son maillage, celui-ci est refait (même nom) avec les réglages actuels (Rings, Keep curve segments). Des dessins sélectionnés avec lui le rejoignent d'abord. Dessins sélectionnés sans container → un container est fait avec eux, puis rempli. Rien de sélectionné → les dessins du côté courant qui ne sont dans aucun container sont groupés et remplis ; s'il n'y en a pas, la palette demande un container.
- Le maillage garde son container (attribut plasmaSource) : modifier un dessin du container (Edit, Bevel point) le refait tout seul, avec les dessins du container.
- Boutons de la sélection sur deux rangées : Path · Container · Fill, puis Thickness · Straighten.


# Avant : v0.19.2

Fait en v0.19.2 (Romain, 5 déc 2026 18 h 16 : « il faut pouvoir manipuler et déplacer une forme comme les cercles ») :
- **Croix de déplacement** au centre de chaque forme en cours ou en édition (rectangle, main levée, polyligne fermée ou éditée, arc, bevel) : la glisser déplace toute la forme, avec ses poignées de tangente, ses coins arrondis et son bevel. Ses raccords à d'autres dessins sont lâchés. Le cercle garde son centre (qui le déplace déjà) ; le segment n'en a pas (saisir son milieu le courbe).
- Sur un scan, la croix est posée comme les autres poignées (à plat sur le plan d'un cercle / rectangle).


# Avant : v0.19.1

Fait en v0.19.1 (Romain, 5 déc 2026 18 h 16 : « le cercle et le carré … doivent conserver leur forme primitive et juste s'aligner sur le scan en restant bien droit ») :
- **Cercle et rectangle sur un scan** : ils ne suivent plus chaque bosse. Le plan moyen du scan autour de la forme est lu (redressé dans l'axe de projection sous 8°), la forme dessinée y est tournée autour de son centre (un cercle reste un vrai cercle, un rectangle garde ses angles droits et ses côtés), et le plan est posé là où le scan passe sous le contour (90 % du scan sous le contour reste dessous). Même chose dans l'aperçu pendant le dessin et pour les poignées.
- **Cercle ajusté (Fit to scan)** : il prend directement le plan de l'ajustement (centre et axe du rond trouvé).
- **Remplissage** : les sommets du contour d'un cercle / rectangle tombent exactement sur le dessin ; ceux de l'intérieur suivent la même rotation puis reviennent sur le scan (sur une face plate, le patch est plat). Un sommet sur un autre dessin qui suit le scan reste sur le scan.
- Sur le sol ou sur un plan net, rien ne change ; une forme vue dans un autre axe que celui où elle a été dessinée est relevée comme avant.


# Avant : v0.19.0

Fait en v0.19.0 (retours de Romain, 5 déc 2026 18 h 16) :
- **Segment courbé** : dès qu'on le courbe, il prend la valeur de « Segments » et le tracé suit la courbe (il restait à 1 segment, donc droit). Retour arrière : de nouveau droit, 1 segment.
- **Main levée** : le nombre de segments est la valeur de « Segments » (avant : selon la longueur du trait, 2 pour un trait court).
- **Poignées de tangente sur un scan** : un point de contrôle hors du scan prend la profondeur de son voisin, il ne tombe plus au sol.
- **Segments enchaînés** : un clic plus loin valide le segment et le suivant part de son bout (raccordé) ; W termine, Échap n'abandonne que le dernier.
- **Changer d'outil** valide le dessin en cours comme W ; un dessin inachevé (un seul point) est abandonné.
- **Remplissage d'un rectangle à un coin arrondi autour d'un cercle** : refusé (« 1 flipped quads ») dans 48 cas sur 108 essayés ; maintenant les points serrés du coin arrondi sont raccordés au cercle par des transitions 3 vers 1, et la meilleure version est gardée : 0 refus sur 108. La courbe fine du contour tient aussi compte des rayons de Bevel point.
- **Tracés plus visibles** : vert un peu plus foncé, traits deux fois plus épais (le trait à main levée en cours est vert, plus blanc).
- **Plan net** gris foncé et plus transparent, grille et bord gris.


# Avant : v0.18.6

Corrigé en v0.18.6 (banc v0.18.5 sur HEAD_BOSS, 5 déc 2026 vers 15 h 45) :
- **Main levée dessinée de trois quarts plus rapide au relâché** : quand la tolérance n'est jamais atteinte (trait replié vu de l'axe), 40 courbes sont essayées ; cela prenait 0,94 s dans Maya. Les échantillons de la courbe, les moindres carrés et la recherche du point le plus proche passent par numpy (recherche par fenêtres de 65 échantillons, qui s'arrête exactement au même point que l'ancienne). Même courbe (écart 1e-13). Hors Maya, pire cas : 1,19 s → 0,29 s.
- **Fermeture de Maya** : le Maya de test plantait à la fermeture depuis la v0.18.4. Ce qui pouvait rester accroché à Maya ou à Qt après la fin de Python est lâché avant : la file des tâches au repos ne reçoit plus que des commandes texte (plus de fonctions Python en attente), et quand Maya quitte (kMayaExiting) l'outil arrête ses minuteries, retire son filtre d'événements, tue ses scriptJobs et lâche le scan, même s'il est encore actif.
- **Banc** : l'attente au repos se fait maintenant pour de vrai (le banc rend la main à Maya et reprend depuis la file au repos) au lieu de `flushIdleQueue` (commande interne non documentée, suspecte pour le plantage) ; options `idle="real" | "flush" | "none"` et `profile=True | False` ; `bench.quit_check(out_dir)` = juste le chemin d'un artiste (palette, scan, outil actif, repos, un segment, Maya quitte avec l'outil actif), écrit `fermeture.json`.


# Avant : v0.18.5

Corrigé en v0.18.5 (profils du banc v0.18.4 sur HEAD_BOSS, 5 déc 2026 vers 14 h 35) :
- **Plus de gel après une main levée qui part hors du scan** : la 1re image après le relâché prenait 4,8 s et le W 2 s de plus. La courbe d'un trait dessiné dans une vue de trois quarts (pas dans l'axe de projection) peut se replier vue depuis l'axe ; sa mise en courbe partait alors loin du scan, et chaque point hors du scan cherchait 48 rayons autour de lui : 400 000 rayons. Maintenant un point hors de la boîte du scan vue dans l'axe ne lance aucun rayon (sur un essai : 144 000 → 200 rayons), le point manquant prend la profondeur de son voisin en un seul passage, et la mise en courbe ne garde jamais une courbe dont les points de contrôle partent loin du trait (s'il le faut : la plus proche du trait parmi celles essayées, plus la dernière).
- **Première icône** : la 1re icône posée dans une session Maya coûtait ~2 s au premier W ; elle est posée au repos sur le nœud d'aperçu caché, juste après l'activation. Le plug-in des dessins est chargé au repos sans toucher à son chargement automatique (qui reste fait au premier W, comme avant).
- **Banc** : l'outil est activé avant l'étape au repos, et une 2e main levée est faite dans une vue qui regarde le long de l'axe de projection, comme l'outil le demande.


# Avant : v0.18.4

Corrigé en v0.18.4 (banc v0.18.3 dans un Maya de test sur HEAD_BOSS, 5 déc 2026 vers 14 h 25 : 7 / 7 outils à la main, fits de la pièce de test 6 / 6 justes, main levée de 241 points validée) :
- **Main levée plus rapide au relâché** : la mise en courbe d'un trait de 241 points prenait 1,36 s dans Maya. Les distances du trait à la courbe sont calculées d'un bloc (numpy) au lieu de 1,4 million d'appels Python ; même courbe exactement (les boucles d'avant restent pour un Maya sans numpy). Hors Maya : 1,6 s → 0,2 s.
- **Premier W plus rapide** : le plug-in des dessins se charge quand Maya est au repos juste après l'activation de l'outil, plus au premier W (1,3 s mesurée pour la première validation).
- **Banc** : profil Python (cProfile) du relâché, de la validation et de la première image qui suit chacun, pour trouver la cause du pic d'affichage isolé (2,9 s une fois) ; correction de l'étape plan net (le remplissage rend une liste).


# Avant : v0.18.3

Corrigé en v0.18.3 (banc v0.18.2 passé dans un Maya de test sur HEAD_BOSS, 5 déc 2026 vers 14 h 10) :
- **Bandeau du mode lisible** : « FLAT PLANE: ON » était un pavé bleu vide et « FREE DRAW » terne. Dans VP2, un rectangle plein tracé avant un texte passe PAR-DESSUS ce texte : le fond est maintenant le fond du texte lui-même (text2d avec taille et couleur de fond). Même correction pour les étiquettes du nombre de segments (pavé sombre, chiffre clair).
- **Fits plus rapides** : chaque face du scan rencontrée par un fit est lue une seule fois, en un appel (voisines, coins et normale avec un seul `setIndex` au lieu de trois), et gardée pour le clic suivant et les réglages en direct (Angle, Tolerance) tant que le scan ne bouge pas. Le cercle d'un flanc teste toutes ses faces d'un bloc (numpy) au lieu d'une boucle. Au repos, juste après le choix du scan, l'outil prépare ce que le premier clic payait (grille de Maya pour le 1er rayon, chargement de numpy).
- **Tuyau cliqué du mauvais côté** : cliquer le dessus d'un cylindre couché disait « the border of this flat face is not round ». Si la surface autour tourne comme un tuyau, le refus donne maintenant l'axe à prendre (« set Projection to Front (+Z) »).
- **Banc** : les gestes visent le scan tel que la vue le montre (pixel le plus proche dont le rayon touche la surface : en v0.18.2 la plupart tombaient à côté), Fit to scan coupé pour les outils à la main et sur le plan net, remplissage du plan limité à ses deux dessins, et **pièce de test aux réponses connues** posée à côté du scan (trou r 2,5 dans un bossage R 6, coin à 90°, tuyau couché ; `core/piece_essai.py`, mêmes clics que les tests hors Maya) : Circle, Arc et Bevel y sont jugés juste ou faux, avec le temps du 1er et du 2e clic et le nombre de faces lues.


# Avant : v0.18.2

Nouveau en v0.18.2 (Romain, 5 déc 2026, 12 h 27, avec une image de référence : « plus comme ça visuellement le plan ; ensuite fais des tests des outils pour optimisation, debug ») :
- **Plan net comme la référence** : bleu clair translucide, une grille fine régulière sur toute sa surface, un bord cyan lumineux (halo large et doux, puis le trait net). Le plan et sa grille sont dessinés avec la profondeur de la scène (on voit où le scan passe devant), le bord reste toujours visible. Le bandeau « FLAT PLANE: ON » en haut de la vue est du même bleu (il était resté vert foncé depuis le passage en anglais : le mode n'était plus reconnu). Le bouton *Flat plane* de la palette est bleu quand il est choisi.
- **Ligne Plane** sous Pick radius (avec Flat plane) : case *Grid* (grille affichée ou non) et *Cells* (cases par côté, 10 par défaut). Affichage seulement : le dessin ne s'accroche pas à cette grille (c'est Snap > Grid).
- **Banc dans Maya étendu à tous les outils** (`plasma_dessin.maya_tool.bench.run(out_dir=...)`) : chaque outil à la main chronométré (Segment, Polyline, Rectangle, Circle par le centre et par le bord, Arc, Bevel), fits Circle / Arc / Bevel de plasma_retopo sur une grille de clics du scan (réussis, faces, temps) et le temps de chaque réglage Angle / Tolerance / Phase, scan déplacé sans Freeze, Redresser, Ctrl+Z / refaire, infobulles des curseurs.
- Un scan déplacé est vu par l'outil même quand un clic a déjà lu sa nouvelle place (les lignes sont alors relevées à nouveau).


# Avant : v0.18.1

Corrigé en v0.18.1 (vu en montrant le plan net dans le Maya de Romain, 5 déc 2026 vers 12 h 30) :
- **Un scan déplacé par son transform (sans Freeze Transformations) est touché là où on le voit.** Le rayon de la souris est maintenant lancé dans l'espace du scan, puis le point touché revient en espace monde. Avant, un clic en plein sur un scan déplacé pouvait répondre « The click misses the scan ». Si le scan bouge pendant que PLASMA est ouvert, ses bornes et ses normales sont relues et les lignes sont relevées à sa nouvelle place.
- **Les curseurs (sliders) ont l'infobulle de leur ligne**, comme le champ à côté (Offset, Segments, Angle, Tolerance, Phase, Rings, Tolerance de Straighten). Le contrôle hors Maya vérifie aussi les curseurs.


# Avant : v0.18.0

Nouveau en v0.18 (retour de Romain du 5 déc 2026, 11 h 40 : « La creation de cercle et bezier ne semble pas inspiré du script que je t'avais joins », « bezier » lu comme Bevel) : **Circle, Arc et Bevel sur le scan reprennent les calculs de plasma_retopo 0.3** (`core/retopo_fit.py`, mêmes fonctions et mêmes valeurs par défaut que `geometry.py` / `core.py` du script) :
- **Région par angle, comme le script.** Le clic fait pousser une région de faces depuis la face cliquée : par angle local + angle à la face cliquée (`grow_region`) pour un flanc rond, par angle + distance au plan de la face cliquée (`grow_planar_region`) pour un dessus plat ou un côté de Bevel. Les normales sont lissées avec les voisines (pas à travers une arête vive) : un scan bruité, dont les petites faces penchent dans tous les sens, garde une région continue.
- **Région captée tracée en sable dans la vue** (son bord), comme la sélection de faces que fait le script. Pour un Bevel, le côté A reste affiché en attendant le côté B.
- **Circle / Arc sur un dessus plat ou un fond de trou** : le bord de la région (sa plus grande boucle) est ajusté par le `fit_circle` du script, cercle dans son propre plan. Bord pas rond (carré...) : refusé.
- **Circle / Arc sur un flanc** : cercle de la section vue dans l'axe de projection, par RANSAC (3 points, 96 essais, graine 42, comme les ajustements robustes du script) puis moindres carrés sur les points retenus. On part des faces autour du clic, puis deux fois plus, jusqu'à un cercle sûr ; ensuite la région garde les faces connectées qui sont sur ce cercle, et on recommence jusqu'à ce qu'elle ne grandisse plus. Un coin arrondi qui continue en murs plats donne donc l'arc du coin seul.
- **Arc** : début et étendue d'après la couverture du flanc (`analyze_cylinder_coverage` du script). « Full turn probable : use Circle » quand le flanc fait le tour, comme le script le suggère sans jamais fermer seul.
- **Bevel** : chaque côté est un plan robuste du script (`robust_plane`, RANSAC 160 essais), orienté comme ses faces ; le coin est la droite d'intersection des deux plans (`plane_intersection`), vue en bout. Le rayon vient de là où les côtés plats s'arrêtent ; la poignée sable le règle ensuite.
- **Axe de travers** : le dessin est un dessin 2D vu dans l'axe de projection. Un bord, un axe de cylindre ou une arête de Bevel penché de plus de 15° par rapport à cet axe serait une ellipse : c'est refusé avec la projection à prendre (le cylindre libre du script, axe tiré des normales, dit laquelle). Jusqu'à 15°, le rayon donné est le vrai rayon, mesuré dans le plan du bord.
- **Réglages du script dans la palette**, sous la case Fit (Circle, Arc, Bevel avec un scan) : **Angle** (18° par défaut, « Angle de région » du script ; scan bruité : le monter), **Tolerance** (Auto, ou une distance en unités de scène, « Tolérance du fit »), **Phase** (Circle et Arc, « Phase angulaire » : tourne le cercle, là où ses segments commencent, ou l'arc). Changer un réglage refait le fit en cours, comme l'aperçu du script : 240 ms après le dernier changement pour Angle et Tolerance, tout de suite pour Phase. Les segments choisis sont gardés.
- **Messages comme le script** : faces captées, RMS, temps du calcul, angle de l'axe quand il n'est pas droit.

Essais hors Maya : 180 tests (dont 12 nouveaux : fond de trou, couronne, bord penché, cylindre couché, flanc bruité avec pointes, phase, angle refait, arc d'un demi-cylindre, Bevel vu de travers, région affichée), couche Maya simulée, palette. Sur le scan bruité de l'engrenage (bruit ±0,012), l'alésage de rayon 2,2 est trouvé à 2,198 (Angle 18°, 103° de flanc capté) et 2,200 (Angle 30°, tour complet). Rendu : `tests/rendu_fit_hors_maya.py`. **Pas encore essayé dans un vrai Maya** : la vitesse de la lecture des faces par l'API de Maya reste à voir sur HEAD_BOSS.


# Avant : v0.17.1

Corrigé en v0.17.1 (retours de Romain du 5 déc 2026, 11 h 40, dans son Maya) :
- **Le dessin s'affiche pendant le glissé**, plus seulement au relâchement. Pendant qu'un outil de Maya glisse (draggerContext), Maya ne fait aucun travail « au repos » : la vue demandée en différé (`scheduleRefresh`) n'était redessinée qu'au relâchement. Pendant un glissé, la vue du geste est maintenant redessinée tout de suite à chaque mouvement (`M3dView.refresh(False, True)`). Le survol sans bouton garde le rafraîchissement différé.
- **Icône du groupe `PLASMA_lines` dans l'Outliner** (et icône de forme de chaque dessin) : `MFnDependencyNode.setIcon` n'existe pas dans l'API 2.0 de Maya 2027, seulement dans l'ancienne API (`maya.OpenMaya`). L'icône passe maintenant par l'ancienne API quand l'API 2.0 ne l'a pas ; un échec est écrit dans le journal au lieu d'être avalé. Maya ne garde pas ces icônes dans le fichier de scène : le plug-in des nœuds les remet après chaque ouverture ou import de scène.


# Avant : v0.17

Nouveau en v0.17 (demande de Romain du 5 déc 2026, 10 h 16 : « un design plus en profondeur, les sliders, checkbox etc... et plus compact, les icônes sont trop gros encore ; pour le cercle possibilité de créer via le côté ou le centre ») :
- **Palette refaite d'après la maquette v2**, compacte et dans les gris de Maya : 270 px de large au lieu de 340, texte 11 px, lignes de 20 px, libellés à droite sur 58 px.
- **Chaque contrôle est dessiné par la palette** (il ne dépend plus du thème de Maya) : case de 12 px verte avec coche sombre (tout le libellé est cliquable), champ sombre sans flèches, curseur fin vert à côté du champ (Segments, Offset, Rings, Tolerance), liste à petit chevron, boutons segmentés pour les choix « l'un ou l'autre ». La molette fait défiler la palette : un champ, une liste ou un curseur ne la prend qu'une fois cliqué.
- **Les 8 outils sur une seule rangée**, boutons de 28 × 26 avec icône de 16 px sans texte (nom dans l'infobulle et à côté du titre « Draw »). Gris au repos, blancs au survol, verts une fois choisis, Bevel point en sable.
- **Support** : Ground / Scan / Flat plane (blanc quand il est choisi, comme le plan dans la vue) remplace le gros interrupteur. Side, Offset, Pick radius et Re-pick n'apparaissent que quand ils servent.
- **Selection** : Path, Fill, Thickness, Straighten sur une rangée ; dessous, seulement les réglages de ce qui est possible (Close, Rings, Keep curve segments, Tolerance). Le bouton conseillé est vert plein.
- **Barre du bas** fixe : Cancel (Esc) / Apply (W) pendant un dessin, Edit selected drawing quand un dessin est sélectionné. Raccourcis et Diagnostic dans le menu « ... » de la barre de titre.
- **Cercle par le centre ou par le bord** (ligne *From*, avec l'outil Circle) : *Center* = centre puis rayon, comme avant ; *Edge* = un point du bord puis le point opposé (le diamètre), en deux clics ou en cliquer-glisser. Les deux points cliqués sont sur le cercle. Ensuite c'est un cercle ordinaire (poignées, segments).

Pas encore vérifié dans Maya : rendu hors Maya seulement (Qt hors écran), 168 tests + 3 bancs.

# Avant : v0.16

Nouveau en v0.16 (demandes de Romain du 5 déc 2026, 9 h 48) :
- **Toute l'interface en anglais** (palette, messages, textes de la vue, Attribute Editor, diagnostic, installateur). Le groupe de rangement s'appelle `PLASMA_lines` ; un ancien `PLASMA_lignes` est toujours retrouvé et utilisé.
- **W valide et l'outil reste actif.** W est aussi le raccourci Translate de Maya. Le filtre clavier le prend même quand le curseur est sur la palette (sauf dans un champ texte). Et si Maya traite W avant nous, l'outil le voit au changement d'outil : il valide le dessin et revient tout seul à PLASMA.
- **Circle, Arc, Bevel ajustés sur le scan d'un clic** (case *Fit to scan*, active dès qu'un scan est pris), comme Trou / Cylindre / Biseau de plasma_retopo :
  - Circle : clic sur le dessus plat d'une forme ronde (bossage, fond de trou) : le cercle passe par son bord ; ou clic sur son flanc : le cercle passe par le flanc vu dans l'axe.
  - Arc : clic sur un flanc arrondi (coin arrondi, cylindre partiel) : l'arc couvre la partie arrondie, pas les murs plats qui la prolongent.
  - Bevel : clic sur les deux faces plates d'un coin arrondi : coin là où elles se croisent, rayon là où elles s'arrêtent.
  - Le résultat reste un dessin en cours, réglable avec ses poignées et Maj + milieu, jusqu'à W. Case décochée, ou sans scan : dessin à la main comme avant.
  - Faces lues autour du clic seulement (15 000 au plus), jamais tout le scan. Une face penchée (ni dessus ni flanc) est refusée avec un message.
- **Bevel point coin par coin** : sur un rectangle, seul le coin pressé s'arrondit (avant : les quatre). Chaque coin garde son rayon. Le coin visé est surligné avant de presser.
- **Icônes** : marque PLASMA (trois lignes de force) dans la barre de titre de la palette et sur le bouton d'étagère, dossier vert pour le groupe, icône par dessin sur le transform et la forme. La version est dans le titre de la fenêtre.
- **Attribute Editor** d'un dessin : en-tête avec la marque PLASMA, ce qu'est le dessin (type, bord / guide, points, segments, rayon, scan) et deux boutons *Edit in PLASMA* / *Open palette* ; le JSON brut et les attributs de localisateur sont cachés.

Pas encore vérifié dans Maya : tout ce qui précède a ses tests hors Maya (164 tests + 3 bancs), pas d'essai dans un vrai Maya.

# Avant : v0.15

Nouveau en v0.15 :
- **Dessin sur le scan plus fluide.** Trois causes de lenteur retirées :
  - à chaque mouvement de souris, la normale du scan était cherchée par une recherche du point le plus proche sur tout le scan (`getClosestNormal`). Elle est maintenant lue sur la face que le rayon vient de toucher, et gardée par face ;
  - à chaque image, toutes les lignes de l'aperçu étaient redécoupées, relevées et lissées (24 passes). L'aperçu garde maintenant les lignes déjà relevées. Pendant un geste, il utilise une version légère (découpe 3 fois plus large, lissage court) ; la ligne exacte revient au relâchement. Le trait main levée n'est plus relissé pendant que la main dessine ;
  - la palette était rafraîchie à chaque mouvement de souris. Elle l'est maintenant à part, au plus 15 fois par seconde, et seule la vue du geste est redessinée pendant un mouvement.
  - aussi : les positions écran des points d'accroche sont gardées tant que la caméra ne bouge pas, et chaque dessin validé garde ses tableaux de points au lieu de relire son JSON à chaque image.
  - Le bouton **Diagnostic** donne les temps mesurés. `plasma_dessin.maya_tool.bench.run(out_dir=...)` rejoue un trait sur le plus gros maillage de la scène et écrit un rapport.
- **Gros interrupteur DESSIN LIBRE / PLAN NET** en haut de la palette (OFF / ON). OFF : le dessin suit le relief du scan. ON : il se pose sur un plan net. Le premier passage sur ON attend un clic sur une face plate. Le plan est gardé : OFF puis ON le remet, **Reposer** en choisit un autre. Le mode est aussi écrit en grand en haut de la vue.
- **Plan net visible dans la vue** : un rectangle blanc, peu opaque, avec un bord blanc léger (à la place de la grille bleue). Il est aligné sur la vue de dessin.
- **Deux composants : Arc et Bevel.**
  - **Arc** : départ, arrivée, puis un point de passage qui le courbe. Les trois points restent déplaçables, Maj + bouton milieu règle les segments.
  - **Bevel** : un angle arrondi. Départ, coin, arrivée ; la poignée sable règle le rayon, Maj + bouton milieu les segments (1 = chanfrein).
- **Outil Bevel point** (fillet de sommet, comme dans 3ds Max) : presse sur un coin d'un tracé, d'un chemin, d'un bevel ou d'un rectangle déjà validé, glisse pour le rayon, relâche : c'est enregistré (Ctrl+Z revient). Le coin d'origine est gardé : glisser à nouveau change le rayon, revenir sur le coin le remet vif. Le champ Segments règle les segments du bevel.
- **Maillage lié aux dessins** : un remplissage garde la liste de ses dessins (bords et guides). Quand l'un d'eux est modifié (Éditer puis W, Bevel point), le remplissage est refait tout seul, sous le même nom, dans le même Ctrl+Z. Si le nouveau remplissage est refusé, l'ancien maillage reste et le message dit pourquoi.
- **Icônes dans l'Outliner** : chaque dessin a l'icône de sa forme (verte : bord, violette : guide), et le groupe `PLASMA_lignes` une icône de dossier.
- **Redresser** est le gros bouton de l'étape 4. **Convertir en courbes Maya** est retiré.
- **Infobulles** sur tous les boutons, cases et champs.
- **Installateur** : PLASMA a sa propre étagère « PLASMA ». Aucune étagère existante n'est modifiée ni enregistrée. Un bouton PLASMA déjà posé est remplacé là où il est.

Limites de la v0.15 :
- Le maillage lié est refait d'après le dessin : un remplissage redressé ou retouché à la main perd ces retouches quand son dessin change. Un assemblage (Raccorder l'épaisseur) n'est plus lié.
- Bevel point : tous les coins arrondis d'un même tracé ont le même nombre de segments. Il ne marche pas sur deux segments séparés qui se touchent : « Créer un chemin » d'abord.
- Le remplissage peut refuser un contour dont les coins viennent d'être arrondis (nombres de points) : le message le dit.

v0.14 :
- **Palette réorganisée comme le workflow** : 1 Support, 2 Dessiner, 3 Construire, 4 Finir, en sections repliables. En haut, une carte « à faire » dit toujours la prochaine action. Le bouton conseillé est mis en avant (vert plein). Un bouton grisé dit dans son infobulle ce qu'il faut sélectionner. Les outils ont des icônes. Bord / Guide est un interrupteur à deux positions.
- **Dessins PLASMA = nœuds à nous** (`plasmaDessin`), et plus des courbes Maya figées. Chaque dessin garde toutes ses données (points dessinés, courbe, segments, bevel, rôle, scan, plan net). Il se dessine lui-même dans la vue (ligne, points de segmentation, vert ou violet, surbrillance à la sélection). Il est sélectionnable dans la vue et l'Outliner, et sauvé avec la scène.
- **Éditer le dessin sélectionné** : le dessin reste dynamique. Ses points, sa courbe et ses segments redeviennent éditables. W enregistre sur le même nœud (Ctrl+Z revient), Échap le laisse tel quel.
- **Créer un chemin** : joint bout à bout les courbes sélectionnées (dessins PLASMA ouverts ou courbes Maya) en une seule ligne. Fermé, le chemin sert de contour (ou de forme intérieure) au remplissage.
- **Remplir la sélection** : avec des dessins sélectionnés, le remplissage ne prend qu'eux.
- **Convertir en courbes Maya** : courbes NURBS simples pour l'export, les dessins restent.

v0.13.2 :
- **textes du viewport lisibles** : le texte du Viewport 2.0 (MUIDrawManager) ne dessine que l'ASCII. Un accent ou un « · » y affichait des carrés puis tout l'alphabet de la police. Les textes de la vue sont maintenant sans accents (« Segment valide », « Echap »). La palette garde les accents.
- **segmentation = Maj + bouton du milieu** (glisser horizontalement), comme les curseurs virtuels de Maya. Maj + clic gauche ne règle plus les segments, et le bouton du milieu seul ne fait rien. Ça marche aussi quand le curseur est hors du sol ou du scan.

v0.13.1 : **correctif viewport** (merci pour le patch). Trois appels à la vue 3D ne suivaient pas l'API Python 2.0 de Maya : `M3dView.numberOf3dViews()` (l'outil refusait de s'activer), `viewToWorld(x, y, point, vecteur)` qui remplit ses deux sorties (aucun clic n'était lu), et `worldToView`, dont le 3e élément vaut vrai quand le point est visible (l'accroche aux points existants ne trouvait rien). Le faux Maya du test de fumée suit maintenant ces signatures de la doc, et vérifie qu'un point visible se reprojette sous le curseur.

Outil Maya 2027 (Windows) pour dessiner des composants de lignes **sur le sol XZ, tous les points à Y = 0**.
Consigne « peu mais bien » : cinq composants, et le soin est mis sur la qualité du geste.

Nouveau en v0.13 : la **retopo hard surface**. Au lieu de suivre le scan rugueux, l'outil retrouve et reconstruit des faces plates et des arêtes droites.
- **Plan de dessin** (début du workflow) : un clic sur une face plate du scan ajuste un plan net sur la zone, une grille le montre dans la vue, et tout le dessin se pose exactement sur ce plan.
- **Redresser la sélection** (fin du workflow) : les faces presque coplanaires (à la tolérance près, 5 % par défaut) sont aplaties sur leur plan moyen, et les arêtes presque alignées sont redressées. Les arêtes vives entre deux plans restent vives.
- Les **données du dessin** sont prises en compte : des traits posés sur un même plan (plan de dessin, ou sol sans scan) restent exactement coplanaires après le redressement.
- Essai sur l'engrenage épais : `tests/essai_redressement.py`, rendu hors Maya `28-redressement-engrenage.png`.

v0.12 : des **pièces en plusieurs parties raccordées**, et plus seulement des formes isolées. Des formes emboîtées (dents > moyeu > trou) se remplissent en **plusieurs parties soudées** par leur bord commun. Le bouton **Raccorder la sélection** relie ensuite le dessus et le dessous d'une pièce par des bandes de quads (flanc des dents, alésage) posées sur le scan : un seul maillage fermé. Essai sur un scan d'engrenage épais : `tests/essai_engrenage.py`.

v0.11 : **installateur à glisser dans le viewport** (bouton d'étagère avec icône, mise à jour propre si déjà installé), clics lus par les rappels officiels du contexte Maya, activation vérifiée étape par étape avec l'erreur affichée dans la palette, et un bouton **Diagnostic**.

v0.10 : les **segments des bevels sont toujours gardés** par le maillage (dans les deux modes), et quand le cercle a moins de segments que le contour, des **transitions 3 vers 1** raccordent les deux au lieu de refuser. Sur un scan, les lignes **enjambent les creux** (fentes, bruit) au lieu de les suivre.

v0.9 : l'**axe de projection** sur le mesh source (dessus, face, côté...), pour dessiner sur un objet comme une perceuse, et un essai sur un scan de perceuse de test (`tests/essai_perceuse.py`, scan fourni en OBJ).

v0.8 : le **mesh source** (scan). Sélectionne le scan, clique « Utiliser la sélection » : tous les composants se posent dessus, et lignes et quads sont **décalés** au-dessus le long de la normale (réglage « Décalage »).

v0.7 : les **lignes guides** (touche **G**, violettes). Ce sont des lignes comme les autres, mais elles ne sont pas des bords : elles guident le remplissage. Fermée autour de la forme intérieure, une ligne guide impose une boucle d'arêtes. Ouverte, du contour à la forme intérieure, elle impose un rayon d'arêtes.

v0.6 : le **bevel** du Rectangle (poignée sable au coin pour le rayon, Maj + glisser pour ses segments), pris en compte par le remplissage, et des engrenages troués dans le banc d'essai (22 formes).

v0.5 : l'option **Respecter les segments** du remplissage, et un banc d'essai de 14 formes (`tests/banc_formes.py`).

v0.4 : le composant **Rectangle** et le **remplissage en quads** entre un contour fermé et une forme fermée à l'intérieur (premier cas : rectangle ou carré + cercle).

Nouveau en v0.3 : le **mode édition des courbes** suit ta capture de référence. Chaque courbe a un polygone de contrôle en pointillés (un seul point de contrôle pour un segment cintré), on saisit la courbe n'importe où pour la cintrer, et elle reste toujours lisse. Il est commun à Segment et Main levée (crayon, puis vectorisation propre, puis édition).

> État : le code est écrit et les tests hors Maya passent. **Il n'a pas encore été lancé dans Maya.** Le premier essai sur ton PC sert à le valider (voir « Premier essai » plus bas).

## Installation (et mise à jour)

1. Décompresser tout le zip.
2. Glisser **`INSTALLER_glisser_dans_maya.py`** depuis l'Explorateur Windows dans une vue 3D de Maya.

C'est tout : le code est copié dans `Documents\maya\2027\prefs\scripts\plasma_dessin`, un bouton **PLASMA** (icône) apparaît sur l'étagère courante et la palette s'ouvre. Clic droit sur le bouton : Ouvrir la palette, Diagnostic, Arrêter l'outil.

**Déjà installé ?** Même geste. L'installateur arrête l'outil, ferme la palette, décharge le plug-in d'aperçu, retire l'ancien code de la mémoire de Maya et du disque (y compris une ancienne copie posée à la main dans `Documents\maya\2027\scripts`), copie la nouvelle version et remplace le bouton au même endroit. Pas besoin de redémarrer Maya. La scène ouverte n'est pas touchée.

À la main, si besoin : `import plasma_dessin; plasma_dessin.show()`.

### Si l'outil ne réagit pas

- La palette affiche maintenant l'erreur d'activation (« Activation impossible (étape) : ... ») au lieu de rester muette.
- Bouton **Diagnostic** en bas de la palette (ou `plasma_dessin.diagnostic()`) : vérifie plug-in, outil Maya, vues 3D et nœud d'aperçu, puis copie le rapport dans le presse-papiers. Il suffit de le coller dans la conversation.
- Le journal est dans `Documents\maya\plasma_dessin_journal.txt`.

## Utilisation

Clique un composant dans la palette : l'outil s'active dans toutes les vues 3D (curseur en croix, bandeau d'aide en haut à gauche de la vue).

| Composant | Geste |
|---|---|
| **Segment** | Deux clics (départ, arrivée), ou cliquer-glisser. Ensuite : mode édition des courbes |
| **Main levée** | Presser et dessiner au crayon. Au relâchement, le trait est vectorisé en courbe propre (peu de points de contrôle, toujours lisse). Ensuite : mode édition des courbes |
| **Tracé** | Un clic par point. Clic sur le premier point pour fermer. W valide une ligne ouverte |
| **Rectangle** | Deux coins opposés, ou cliquer-glisser (aligné sur X et Z). Les dimensions s'affichent pendant le geste. Ensuite, tirer la **poignée sable du coin** vers l'intérieur arrondit les 4 coins (bevel), et **Maj + bouton milieu** (glisser) règle ses segments (1 = chanfrein, jusqu'à 24) |
| **Cercle** | Clic au centre puis clic au rayon, ou cliquer-glisser. Puis **Maj + bouton milieu**, glissé horizontalement, pour régler les segments |

**Mode édition des courbes** (Segment et Main levée, avant W)

| Geste | Effet |
|---|---|
| Survoler la ligne | Un point de saisie sable apparaît sous le curseur |
| **Tirer la ligne**, n'importe où | La cintre : le point saisi suit exactement le curseur, les extrémités restent fixes |
| Tirer un **point de contrôle** (sable, polygone en pointillés) | Déforme la courbe, qui reste lisse (spline quadratique) |
| Tirer une **extrémité** | La déplace, avec accroche aux points existants |
| **Maj + bouton milieu**, glissé horizontalement | Nombre de segments (1 à 64), points répartis à intervalles égaux, nombre affiché dans l'étiquette |
| **Retour arrière** | Segment cintré : le redresse. Main levée : efface le trait pour le redessiner |

Un segment reste droit (polygone caché) tant qu'on ne l'a pas cintré. Un segment cintré a un seul point de contrôle, une main levée en a autant que nécessaire (le moins possible pour coller au trait à 5 px près).

| Touche / geste | Effet |
|---|---|
| **W** ou Entrée | Valide le composant (crée la courbe, annulable par Ctrl+Z) |
| **Échap** | Annule le composant en cours |
| **Retour arrière** | Retire le dernier point (ou rouvre un tracé fermé, redresse un segment, efface un trait main levée) |
| Glisser un point déjà posé | L'ajuste avant validation. Glisser le centre du cercle le déplace entier |
| **Ctrl** maintenu | Dessin libre, sans accroche |
| Alt + souris | Caméra Maya, inchangée |

**Retour visuel pendant le dessin**
- Un fantôme en pointillés suit le curseur, avec la longueur (ou le rayon) affichée à côté.
- Une croix fine indique l'accroche à la grille. Un anneau sable indique l'accroche sur un point existant.
- Les points des composants déjà validés restent visibles en petit.
- Sur le cercle, le point de départ (phase) est sable et fixe. Les autres points sont des anneaux verts qui se redistribuent quand on change la segmentation.
- Pendant Maj + bouton milieu, le nombre de segments s'affiche en grand près du curseur. On compte 1 segment tous les 12 px, entre 3 et 64. Relâcher le bouton ou Maj garde la valeur sans valider.

**Ligne guide** : **G** (ou le bouton « Ligne guide » de la palette) bascule entre ligne de bord (verte) et ligne guide (violette). Tous les composants peuvent être des guides : Segment, Main levée, Tracé, Rectangle, Cercle. Pendant la pose, une guide est en tirets violets ; validée, c'est une courbe violette plus fine, nommée `plasma_guide_…`, avec `"role": "guide"` dans `plasmaData`. G pendant un dessin change aussi le composant en cours.

**Mesh source (scan)** : section « 1 Support » de la palette.
- Sélectionne le mesh scan dans la scène, puis **Scan : prendre la sélection**. **Sol** revient au sol Y = 0.
- La souris vise le scan (premier point touché, dans toutes les vues). Hors du scan, rien n'est posé.
- **Projection** : l'axe dans lequel le dessin est posé sur le scan. Dessus (+Y) pour un terrain ou le dessus d'un objet ; Face (+Z), Arrière (-Z), Droite (+X), Gauche (-X), Dessous (-Y) pour les autres côtés. Le dessin se fait dans le plan de cet axe, chaque point est relevé sur le premier point du scan vu depuis ce côté. Dessine dans la vue Maya qui regarde dans cet axe (vue de face pour +Z, etc.). Changer d'axe est refusé pendant un dessin (W ou Échap d'abord).
- Les accroches (grille, points existants) et le remplissage se calculent dans le plan de l'axe, puis sont relevés. Les composants faits dans un autre axe restent accrochables : leurs points 3D sont reprojetés.
- Les quads ont leurs normales tournées vers l'observateur de l'axe.
- **Décalage** (0,1 par défaut, unités de la scène) : lignes et quads sont posés à cette distance du scan, le long de sa normale, pour ne pas être pile dans le scan. Il s'applique aux prochaines validations et au prochain remplissage (pas aux courbes déjà créées).
- Les courbes validées **épousent le scan** : chaque segment est redécoupé (pas de 1/200 de la taille du scan) puis relevé. Elles sont ensuite lissées sans jamais passer sous le scan : elles enjambent les creux (fentes, trous, bruit) et gardent les bosses. Les points dessinés restent dans `plasmaData["points"]`, avec `"surface": {"mesh", "offset"}`.
- Les quads, eux, sont plats entre leurs sommets. Après Remplir, l'outil mesure l'écart entre chaque arête et le scan : si une bosse du scan dépasse au-dessus d'une arête, le message le dit (augmenter le décalage ou les segments). Des sommets hors du scan prennent la hauteur de leur voisin, et le message le signale aussi.
- Performance : le scan n'est **ni sélectionné, ni modifié, ni parcouru** sommet par sommet. L'outil ne fait que des lancers de rayon (`MFnMesh.closestIntersection` avec la grille d'accélération de Maya), et met les hauteurs en cache.
- Limite : la projection est plane. Une zone très inclinée par rapport à l'axe (bord d'un cylindre vu de côté) donne des quads étirés en 3D : dessine-la depuis un autre axe. Les parties cachées depuis l'axe ne sont pas atteignables.
- Essai perceuse (scan de test, 15 000 sommets bruités, `plasma_tests/perceuse_scan_test.obj`) : carter de côté, poignée de côté, mandrin de face, dessus du carter. Aucun quad retourné, tous devant le scan. Le dessus du carter, très courbe, avec un cercle de 16 segments respecté, donne des quads trop grands : le scan dépasse de 3 arêtes et l'outil le signale. En densité libre, plus aucune.

**Accroche** : grille (pas de 0,5 / 1 / 2 / 5 unités de scène) et points existants (rayon de 12 px à l'écran). Partir d'un point existant crée un composant **distinct**, qui garde une référence vers ce point (`refs` dans les données).

## Remplissage en quads

Dans la palette, section **3 Construire**, clique **Remplir en quads** une fois les composants validés.

- Cas pris en charge pour l'instant : **un contour fermé extérieur** (rectangle, tracé fermé) **qui contient une forme fermée** (cercle, tracé fermé). Les composants ouverts sont ignorés.
- **Respecter les segments : oui** (par défaut). Le cercle garde exactement ses points : sa segmentation (Maj + bouton milieu) décide du nombre de quads autour. Le contour reçoit le même nombre de points en gardant ses coins. Par exemple, un cercle de 20 segments donne 5 points par côté de carré. Deux cercles de segmentations différentes sont refusés dans ce mode.
- **Respecter les segments : non**. L'algorithme ignore le nombre de points des cercles (et autres courbes segmentées) et les replace librement sur la courbe exacte. Il choisit lui-même la densité (quads à peu près carrés, multiple du nombre de coins) et oriente les points intérieurs face aux points extérieurs. Les coins des rectangles et tracés restent toujours gardés.
- **Bevels** : tous leurs segments sont gardés exactement, dans les deux modes (chaque point du bevel est un sommet du maillage). En mode non, les côtés droits reçoivent en plus des points à la densité choisie par l'algorithme.
- **Transitions 3 vers 1** (mode oui) : si le contour a plus de points que la forme intérieure (bevel très segmenté, dents, cercle 24 autour d'un cercle 12), les colonnes en trop se referment deux par deux près de la forme intérieure : 3 arêtes deviennent 1, avec 4 quads et 2 sommets ajoutés. Elles se placent là où le contour est le plus dense (les bevels). Il faut un écart de points pair (sinon, ajoute ou enlève 1 segment au cercle). Le cas inverse, forme intérieure plus segmentée que le contour, reste refusé, de même que les transitions avec des lignes guides.
- Les sommets d'un **tracé** ou d'un **rectangle** sont toujours gardés : ce sont des points voulus.
- Plusieurs variantes sont calculées (correspondance plus ou moins radiale, lissage plus ou moins fort) et la meilleure est gardée : aucun quad retourné, aucun point hors de la zone, angles les plus droits.
- Les rayons partent du cercle vers le contour, presque radialement, sans torsion.
- **Anneaux** : « Auto » choisit le nombre de rangées qui donne les quads les plus carrés. Tu peux aussi l'imposer.
- Le résultat est un maillage de quads uniquement, sur Y = 0, normales vers le haut. Il est créé en une seule commande annulable (Ctrl+Z).
- Les cas refusés sont expliqués : pas de contour, forme qui déborde, plusieurs formes intérieures, ou quads qui se croiseraient.
- Engrenage troué : fonctionne dans les deux modes. En mode oui, un trou moins segmenté que les dents passe par des transitions (ex. 12 dents à 60 sommets, trou de 48 : 6 transitions). Les quads du bout des dents restent les plus déformés.
- **Lignes guides** (violettes) : elles ne sont jamais des bords.
  - **Fermée**, entre le contour et la forme intérieure (elle doit l'entourer) : elle devient une boucle d'arêtes. Le pont est coupé en bandes, chacune avec ses anneaux. Plusieurs guides fermées imbriquées sont acceptées.
  - **Ouverte**, du contour à la forme intérieure : elle devient un rayon d'arêtes qui suit sa forme, droite ou courbe. Ses bouts doivent toucher les deux formes (accroche aux points, ou franchir la ligne). Entre deux guides, toutes les boucles reçoivent le même nombre de segments, donc les rayons tombent exactement sur les guides.
  - En mode oui, le bout d'une guide va au sommet le plus proche du cercle, et la guide est recalée en douceur sur ce sommet. Deux formes respectées doivent avoir le même nombre de segments entre deux guides.
  - Refus expliqués : guide qui ne touche pas une des formes, guides qui se croisent, guide fermée qui coupe une forme ou n'entoure pas la forme intérieure. Une guide hors du contour est ignorée.
  - **Anneaux** imposé : le total est réparti entre les bandes, selon leur largeur.
- **Plusieurs parties emboîtées** (v0.12) : chaque boucle qui contient directement une autre boucle forme une partie avec elle (ex. dents > moyeu > trou = couronne dentée + moyeu). Les parties sont remplies de l'extérieur vers l'intérieur, et le bord commun garde exactement les mêmes sommets des deux côtés : un seul maillage soudé, sans fente ni sommet en T. Deux formes côte à côte dans le même contour restent refusées.
- **Avec un mesh source**, « Remplir » ne prend que les composants dessinés dans l'axe de projection courant. Le dessus (+Y) et le dessous (-Y) d'une pièce se superposent vus dans l'axe : on remplit l'un, puis l'autre.
- **Raccorder l'épaisseur** (v0.12) : sélectionne les remplissages qui se font face (ex. dessus et dessous), puis clique. Les bords libres qui ont le même nombre de sommets et se font face sont reliés par des bandes de quads. Les bandes réutilisent exactement les sommets des bords, et leurs rangées intérieures se posent sur le scan (rayon court le long de la normale de la bande), avec le même décalage. Les remplissages d'origine sont remplacés par un seul maillage `plasma_assemblage_NN`, et Ctrl+Z annule le tout. Anneaux > 0 impose le nombre de quads dans la hauteur ; sinon, quads à peu près carrés, au moins 3 sur un scan (v0.13 : avec 2 rangées, le flanc penchait de 4 à 6° en suivant le scan). Le scan n'est jamais lu sommet par sommet : seuls les remplissages sélectionnés le sont, et un maillage de plus de 20 000 faces est refusé.
- Essai engrenage épais (`tests/essai_engrenage.py`, rendu `27-engrenage-epais-assemblage.png`, hors Maya) : 12 dents, moyeu, alésage, chanfreins, scan bruité. Le résultat est un maillage fermé et étanche, uniquement des quads, d'un seul tenant, orienté de façon cohérente, avec Euler = 0 (anneau). Aucun sommet ni arête dans la matière. Distance au scan de 0,005 à 0,108 pour un décalage de 0,08. Les plus proches sont aux creux entre deux dents.
- Limites connues : angle minimal de 20° sur la face, au flanc des dents (le contour des dents est relié directement au cercle du moyeu). Pour un raccord, les deux bords doivent avoir le même nombre de sommets.
- Limite connue : un contour **concave** (en L par exemple) donne des quads valides mais étirés (angle minimal 12 à 14°). Il faudra découper la zone en plusieurs patchs.

## Hard surface : plan de dessin et redressement (v0.13)

Le workflow complet sur un scan de pièce mécanique :

1. **1 Support** : sélectionner le scan, « Scan : prendre la sélection », choisir le côté (projection).
2. **Plan de dessin** : « Plan net : poser d'un clic », puis un clic sur une face plate du scan (le dessus de l'engrenage par exemple).
3. Dessiner les formes : elles se posent sur le plan, pas sur le scan.
4. **Remplir**.
5. Autre face : changer de projection (Dessous), reposer un plan de dessin, dessiner, Remplir.
6. **Raccorder l'épaisseur**.
7. **Redresser**.

**Plan de dessin** (« Plan net » dans la section « 1 Support » de la palette)
- Le clic lance un rayon sur le scan. Autour du point touché, une grille de 11 × 11 rayons (dans un disque de rayon « Zone », Auto = 4 % de la taille du scan) donne des points du scan. Un plan est ajusté par moindres carrés. Les points trop loin (plus de 2,5 fois l'écart médian : bosse, bord, rayure) sont écartés, puis le plan est réajusté.
- Le message donne le nombre de points gardés, l'écart quadratique et l'inclinaison du plan sur l'axe de projection. Un plan incliné de plus de 70° sur l'axe est refusé : il faut changer de projection.
- Une **grille bleue** de 12 lignes dans chaque sens montre le plan dans la vue (aperçu seulement, rien n'est écrit dans la scène).
- Tant que le plan est posé, chaque point dessiné est **exactement sur le plan** (plus le décalage, le long de sa normale). Les courbes ne suivent plus le scan, et les quads non plus. Le contrôle de dépassement après Remplir se fait toujours contre le scan.
- Échap annule un clic de pose en attente. **Retirer** enlève le plan : le dessin suit à nouveau le scan. Changer de mesh source ou de projection retire aussi le plan.
- Le plan posé est gardé dans `plasmaData["surface"]["plane"]` des courbes validées.
- Sans scan, le sol Y = 0 sert déjà de plan exact.

**Redresser** (section « 4 Finir »)
- Sélectionner un ou plusieurs maillages PLASMA (remplissage ou assemblage), régler la **Tolérance** (5 % par défaut), cliquer. Le scan est ignoré s'il est sélectionné. Un maillage de plus de 20 000 faces est refusé.
- **Tolérance** : pour 5 %, deux faces voisines appartiennent au même plan si leurs normales diffèrent de moins de 5,7° (pente de 2 × 5 %), et si leurs sommets sont à moins de 5 % de la taille de la zone du plan moyen. Ainsi 2, 4 ou 100 faces à peu près plates deviennent un seul plan, et leurs sommets sont projetés sur le plan moyen (normale moyenne pondérée par l'aire).
- Les faces du bord d'un plan sont acceptées plus largement (jusqu'à 17°) quand leurs autres sommets sont déjà sur une arête vive. Elles ne comptent pas dans la normale moyenne, pour ne pas la pencher.
- **Arêtes droites** : une suite d'arêtes qui tourne de moins de 5,7° à chaque sommet, et qui s'écarte de moins de 5 % de sa longueur, est redressée sur sa droite moyenne (flanc vertical d'une dent, génératrice de l'alésage). Si elle longe un seul plan, elle reste dans ce plan.
- **Arêtes vives** : un sommet sur 2 ou 3 plans est placé à leur intersection exacte. Le coin d'une boîte est donc un vrai coin, et l'arête entre le dessus et un flanc est une vraie droite. Les faces d'un cylindre (alésage) restent des colonnes plates séparées : rien n'est fusionné au-delà de la tolérance.
- **Données du dessin** : chaque remplissage garde dans l'attribut `plasmaPlanes` quels sommets ont été dessinés sur un même plan (plan de dessin, sol sans scan). Le redressement les remet exactement sur un même plan, prioritaire sur ce qu'il détecte, même au-delà de la tolérance. Raccorder garde cette information pour les deux faces de l'assemblage. Sans plan exact (dessin qui suit le scan), le groupe n'est utilisé que s'il est plat à la tolérance près.
- Les déplacements sont limités à 0,6 fois la longueur des arêtes voisines, pour ne jamais retourner un quad. Le message donne le nombre de plans, d'arêtes droites, de coins vifs et les déplacements.
- Un seul pas d'annulation (commande `plasmaSetPoints` du plug-in) : Ctrl+Z remet les sommets d'origine, Ctrl+Y refait. La topologie ne change pas : même nombre de sommets, mêmes quads, maillage toujours étanche.
- Essai engrenage épais (`tests/essai_redressement.py`, rendu hors Maya `28-redressement-engrenage.png`) :

| | A. Suit le scan (v0.12) | B. + Redresser 5 % | C. Plan de dessin + Raccorder + Redresser |
|---|---|---|---|
| Écart de hauteur du dessus | 0,170 | 0,004 | 0,032 |
| Pli sur les flancs des dents | 6,6° | 0,0° | 0,0° |
| Arêtes verticales des flancs (écart à la droite) | 0,029 | 0,000 | 0,000 |
| Pli dans l'alésage | 13,4° | 0,0° | 0,0° |
| Étanche, rien dans la matière | oui | oui | oui |
| Distance au scan (décalage 0,08) | 0,005 à 0,108 | 0,029 à 0,193 | 0,035 à 0,197 |

- Limites connues :
  - Le plan posé d'un clic hérite du bruit local du scan : sur l'engrenage, il penche de 0,14°, soit 0,032 d'écart de hauteur d'un bord à l'autre du dessus (contre 0,004 avec la moyenne sur tout le dessus en B). Agrandir la « Zone » le réduit.
  - Redresser éloigne certains sommets du scan (jusqu'à 0,19 pour un décalage de 0,08) : c'est voulu, le plan moyen remplace la surface rugueuse.
  - Les quads de transition près de l'alésage (remplissage 2D) gardent un angle presque plat (171 à 179°) : le redressement ne change pas la topologie.

## Palette (v0.14)

De haut en bas, dans l'ordre du travail :

- **Carte « à faire »** : la prochaine action, selon l'outil et la sélection Maya. Par exemple « Créer un chemin avec les 4 courbes sélectionnées », « Remplir en quads entre les 2 formes fermées sélectionnées » ou « Redresser le maillage sélectionné ». Pendant un dessin, c'est l'aide du geste en cours. Dessous, en orange, le dernier message (résultat, refus expliqué). La pastille « Outil actif / inactif » en haut à droite active ou coupe l'outil.
- **1 Support** (replié par défaut, résumé à droite : « Sol Y = 0 », « Scan · Dessus », « Plan net ») : scan (prendre la sélection, ou « Sol » pour revenir au sol), côté de projection, décalage, plan net d'un clic et sa zone.
- **2 Dessiner** : les cinq outils avec icône, Ligne Bord / Guide (G), Segments, Accroche (grille, pas, points), **Éditer le dessin sélectionné**, Annuler / Valider (« Enregistrer » pendant une édition).
- **3 Construire** (résumé : ce qui est sélectionné) : **Créer un chemin** (+ Fermer), **Remplir en quads** (« la sélection » si des dessins sont sélectionnés, sinon « tout »), Anneaux, Respecter les segments, **Raccorder l'épaisseur**.
- **4 Finir** : **Redresser** (+ Tolérance).
- **? Raccourcis** (replié).

La section de l'étape conseillée a un bord vert. Les boutons qui attendent une sélection sont grisés tant qu'elle manque. La palette suit la sélection Maya en direct (scriptJob « sélection changée », retiré à la fermeture).

## Créer un chemin (v0.14)

- Sélectionne des courbes ouvertes : dessins PLASMA (segments, mains levées, tracés ouverts) et/ou courbes NURBS Maya. Puis **Créer un chemin**.
- Les morceaux dont les bouts se touchent sont mis bout à bout, dans le bon sens, quel que soit l'ordre de sélection. La tolérance est de 0,5 % de la taille de l'ensemble : les bouts accrochés (identiques) se joignent, et des courbes Maya presque jointives aussi.
- Si la chaîne revient sur son départ, le chemin est **fermé** : il sert de contour ou de forme intérieure à Remplir. Sinon il reste ouvert, et le message donne l'écart entre ses bouts. La case **Fermer** le ferme par un segment droit.
- Les points de chaque morceau sont gardés (leur segmentation devient celle du chemin), et la jonction n'est comptée qu'une fois. Au remplissage, tous les points d'un chemin sont gardés, comme pour un tracé.
- Les dessins PLASMA joints sont **remplacés** par le chemin. Les **courbes Maya ne sont jamais modifiées** : le chemin est créé à côté. Ctrl+Z annule tout.
- Courbe Maya de degré 1 : ses CV. Degré 3 ou plus : 4 points par travée (au moins 8).
- Les formes déjà fermées de la sélection sont laissées telles quelles. Des morceaux loin les uns des autres donnent plusieurs chemins.
- Un chemin s'édite comme un tracé (points déplaçables) et reste un chemin.

## Éditer un dessin (v0.14)

- Sélectionne **un** dessin PLASMA (dans la vue ou l'Outliner), puis **Éditer le dessin sélectionné**. L'outil s'active, le dessin reprend sa forme d'édition et son nœud se cache pendant ce temps (l'aperçu le remplace) :
  - segment, main levée : extrémités, polygone de contrôle, segments ;
  - cercle : centre, rayon, phase, segments ;
  - rectangle : coins, bevel et ses segments ;
  - tracé et chemin : chaque point, fermé ou non.
- Le rôle (bord / guide) et le support d'origine sont repris. Le plan net d'origine est reposé tout seul. L'accroche ignore les points du dessin édité (pas d'accroche sur lui-même).
- **W** (ou « Enregistrer ») réécrit le même nœud (même nom, même identifiant), en un pas d'annulation. **Échap** laisse le dessin tel quel. L'outil et le rôle d'avant sont remis ensuite.
- Refus expliqués : dessin posé sur un scan alors qu'aucun scan n'est pris (et l'inverse), dessin fait dans une autre projection, autre dessin en cours.
- Une ancienne courbe PLASMA (v0.13 et avant) s'édite aussi : à l'enregistrement, elle est remplacée par un nœud PLASMA.

## Résultat dans la scène

Chaque validation crée un **nœud PLASMA** sous le groupe `PLASMA_lignes`, en un seul pas d'annulation : un transform `plasma_<type>_NN` (verrouillé, les données sont en coordonnées monde) et sa forme `plasmaDessin` (plug-in `plasma_dessin_noeuds`).
- L'attribut `plasmaData` de la forme garde tout en JSON : type, points dessinés, fermeture, centre, rayon, phase, coins, bevel, segments, polygone de contrôle, références de départ, rôle, et avec un scan `surface` (scan, décalage, axe, points 3D, plan net). La clé `draw3d` est la ligne affichée (elle épouse le scan).
- Le nœud se dessine dans le Viewport 2.0. Bord : ligne verte de 2 px. Guide : violette en tirets. Points de segmentation affichés (sommets du futur maillage). Sélectionné : ligne claire plus épaisse.
- **Plug-in des dessins** : chargé avec l'outil et marqué en **chargement automatique** au démarrage de Maya (installateur et outil), pour que les scènes avec des dessins s'ouvrent bien. Il n'est jamais déchargé de force quand la scène contient des dessins. Son code ne contient que l'enveloppe du nœud : l'aspect vient du paquet, donc une mise à jour de PLASMA s'applique sans le décharger.
- Sur un PC sans PLASMA, une scène avec des dessins s'ouvre avec des nœuds « inconnus » : Maya garde leurs données, ils réapparaissent quand PLASMA est installé. (La conversion en courbes Maya a été retirée en v0.15.)
- Les **anciennes courbes PLASMA** (v0.13 et avant, courbe NURBS avec `plasmaData`) sont toujours lues : accroche, remplissage, chemin, édition.
- Les remplissages et assemblages ont un attribut texte `plasmaPlanes` (v0.13) : les groupes de sommets dessinés sur un même plan, lus par Redresser.

L'aperçu n'écrit rien dans la scène. Il passe par un nœud temporaire du Viewport 2.0, jamais sauvegardé, qui est supprimé quand on quitte l'outil. Choisir un autre outil Maya (Q, W hors vue, etc.), ouvrir une scène ou fermer la palette désactive l'outil. Un composant en cours n'est pas perdu : il réapparaît quand on réactive l'outil.

## Choix faits pour cette étape (à rediscuter)

- **Sept composants** (v0.15 : Arc et Bevel), plus l'outil Bevel point.
- Main levée : tolérance de vectorisation de 5 px à l'écran, et un léger lissage enlève le tremblement de la main. Le nombre de segments de départ dépend de la longueur du trait (1 pour 40 px), puis se règle avec Maj + bouton milieu.
- Un trait main levée qui revient sur son départ n'est pas encore fermé automatiquement.
- **Pas de mode « Reprendre un point »** séparé : l'accroche aux points existants est toujours active (et se coupe avec Ctrl ou la case à cocher). L'anneau sable montre clairement quand on part d'un point existant.
- **Changer de composant pendant un dessin est refusé**, avec un message : il faut d'abord W ou Échap, pour que rien ne soit perdu en silence.
- **Redistribution des points instantanée**, sans animation de 190 ms, pour qu'il n'y ait aucune latence dans Maya. Une animation pourra être ajoutée si le geste manque de lisibilité.
- Le dernier nombre de segments choisi devient la valeur par défaut du cercle suivant.

## Organisation du code

```
plasma_dessin/
  core/geometry.py      géométrie pure (rayon/sol, grille, cercle, segmentation)
  core/spline.py        courbe à polygone de contrôle, vectorisation du crayon, répartition régulière
  core/fill.py          remplissage en quads entre deux boucles fermées, guidé par les lignes guides
  core/surface.py       mesh source : relevé vertical, décalage le long de la normale, lignes qui épousent le scan
  core/assembly.py      parties emboîtées soudées, raccords 3D entre bords (épaisseur), contrôle d'étanchéité
  core/straighten.py    redressement hard surface : plans presque plats, arêtes presque droites, coins vifs
  core/texte.py         textes du viewport en ASCII (MUIDrawManager ne dessine pas les accents)
  core/chemin.py        chemin : courbes ouvertes jointes bout à bout (fermé = contour)
  maya_tool/plasma_dessin_noeuds.py   plug-in du nœud de dessin plasmaDessin (enveloppe seulement)
  maya_tool/dessin_vue.py              aspect des nœuds de dessin dans la vue (rechargé avec le paquet)
  maya_tool/surface.py  mesh source dans Maya : lancers de rayon accélérés (closestIntersection)
  core/session.py       machine d'états du dessin, sans Maya, entièrement testée
  maya_tool/controller.py   clics via le contexte Maya, survol par suivi du curseur, rayon → sol, cycle de vie
  maya_tool/diagnostic.py   vérification de l'installation, rapport copié dans le presse-papiers
  maya_tool/plasma_dessin_preview.py   plug-in d'aperçu Viewport 2.0 (MUIDrawManager)
  maya_tool/scene.py    création des courbes (annulable), lecture des points d'accroche
  maya_tool/palette.py  palette ancrable PySide6
tests/test_core.py, test_fill.py, test_surface.py, test_assembly.py, test_straighten.py, test_texte.py,
  test_chemin.py, test_dessin_vue.py, test_v015.py    156 tests du noyau (Python seul)
tests/banc_formes.py                banc d'essai du remplissage sur 22 formes, dans les deux modes
tests/banc_guides.py                banc des lignes guides : sans guide / guides oui / guides non
tests/scan_perceuse.py              scan de test type perceuse (procédural, bruité), export OBJ
tests/essai_perceuse.py             essai du mesh source sur ce scan, mesures 3D et planche
tests/charger_obj.py                charge un vrai scan OBJ pour rejouer les essais hors Maya
tests/smoke_couche_maya_hors_maya.py  fumée de la couche Maya avec faux modules + PySide6
tests/installateur_hors_maya.py       installateur : 1re installation puis mise à jour, faux Maya
tests/scan_engrenage.py              scan de test engrenage épais (OBJ exportable)
tests/essai_engrenage.py             essai complet dessus + dessous + raccords, rendu hors Maya
tests/essai_redressement.py          essai du plan de dessin et du redressement sur l'engrenage, rendu hors Maya
tests/faux_maya.py                   faux Maya (cmds, API 2.0) partagé par la fumée et les essais
tests/essai_ui_hors_maya.py          essai de bout en bout v0.14 (nœuds, chemin, édition, palette), rendu avant / après
```

Lancer les tests (depuis ce dossier) : `python -m unittest discover -s tests`

## Premier essai dans Maya : points à vérifier

Ce sont les endroits que je n'ai pas pu exécuter. Si l'un d'eux casse, envoie-moi le message du Script Editor.

0. Glisser l'installateur : bouton PLASMA sur l'étagère, palette ouverte. Le glisser une 2e fois : toujours un seul bouton, palette rouverte.
1. La palette s'ouvre et s'ancre. Clic sur Rectangle : le bouton du haut passe à « Outil actif » (sinon, le message rouge et le Diagnostic disent pourquoi).
2. Le plug-in d'aperçu se charge (`plasma_dessin_preview`), le bandeau d'aide apparaît dans la vue, lisible, sans carrés ni alphabet (v0.13.2).
3. Le fantôme suit le curseur **sans clic** (vue perspective et vue de dessus).
4. Le point posé tombe exactement sous le curseur. Sur écran 4K avec mise à l'échelle Windows, vérifie aussi qu'il n'y a pas de décalage.
5. **W** valide et n'active pas l'outil Déplacer. Échap et Retour arrière fonctionnent.
6. Alt + souris tourne toujours la caméra.
7. Ctrl+Z retire la dernière courbe validée, et l'accroche ne vise plus ses points.
8. Q (sélection) désactive proprement l'outil, sans aperçu résiduel. Le relancer reprend le dessin en cours.
9. Main levée : le trait brut suit la main sans retard, et la courbe propre apparaît au relâchement.
10. Tirer la ligne d'un segment, un point de contrôle, Maj + bouton milieu : tout reste fluide.
11. Rectangle + cercle, puis Remplir : le maillage apparaît, Ctrl+Z l'enlève, Ctrl+Y le remet.
12. Enregistrer puis rouvrir : les dessins `PLASMA_lignes` (nœuds plasmaDessin) sont dans le fichier et réapparaissent tels quels, sans le nœud d'aperçu.
13. G dans la vue bascule en ligne guide (bandeau violet) sans déclencher le « répéter la dernière commande » de Maya.
14. Une guide validée est violette dans la vue, et Remplir annonce « 1 ligne guide ».
15. Mesh source sur un vrai scan : la souris colle au scan sans latence, même high poly. Vérifier aussi que les lignes validées l'épousent et que les quads flottent au-dessus.
16. Mesh source : supprimer le scan ou ouvrir une scène repasse proprement au sol Y = 0.
17. Importer `perceuse_scan_test.obj`, le prendre comme mesh source, Projection Face (+Z), dessiner dans la vue de face : les lignes collent au flanc du carter.
18. Engrenage : importer `engrenage_scan_test.obj`, le prendre comme mesh source. Projection Dessus : Tracé des dents, cercle moyeu (60), cercle alésage (30), Remplir : « 2 parties soudées ». Projection Dessous : mêmes formes (accroche sur les points du dessus), Remplir. Sélectionner les deux remplissages, Raccorder : « maillage fermé, étanche ».
19. Plan de dessin : « Plan net : poser d'un clic », clic sur le dessus de l'engrenage. La grille bleue apparaît sur le dessus, sans décalage visible avec le scan. Le message donne une inclinaison de moins de 1°.
20. Dessiner sur ce plan : les points tombent sous le curseur, sur la grille. Retirer le plan : le dessin suit à nouveau le scan.
21. Redresser : sélectionner l'assemblage, Redresser. Le dessus devient plat et les flancs droits. Ctrl+Z remet le maillage d'avant, Ctrl+Y le redresse à nouveau.
22. Enregistrer puis rouvrir la scène avec un assemblage, puis Redresser : le message compte toujours « 2 plans du dessin » (attribut `plasmaPlanes` gardé).
23. Palette v0.14 : la carte « à faire » change quand on sélectionne (2 dessins fermés : « Remplir... », 1 maillage : « Redresser... »), sans cliquer ailleurs. Les boutons grisés disent quoi sélectionner.
24. Dessins PLASMA : un segment validé s'affiche en vert avec ses points. Clic dessus dans la vue (outil Sélection, Q) : il se sélectionne et s'éclaircit. Il apparaît aussi dans l'Outliner sous `PLASMA_lignes`.
25. Éditer : sélectionner un cercle, « Éditer le dessin sélectionné », Maj + bouton milieu pour changer les segments, W. Le même nœud est mis à jour ; Ctrl+Z remet l'ancien cercle.
26. Chemin : 4 segments bout à bout (accroche aux points), les sélectionner, « Créer un chemin » : un seul chemin fermé remplace les 4. Puis un cercle dedans, sélectionner les deux, « Remplir la sélection ».
27. Chemin depuis une courbe Maya (CV Curve Tool) : la courbe Maya reste intacte, un chemin PLASMA est créé à côté.
28. Fermer Maya, le rouvrir, ouvrir la scène avec des dessins : ils s'affichent sans rien faire (plug-in en chargement automatique). Glisser l'installateur avec des dessins dans la scène : ils restent affichés.
