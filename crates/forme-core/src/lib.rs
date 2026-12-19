//! Forme core: scene model, SDF bytecode, CPU evaluation, meshing and export.
//! Pure Rust, no platform dependencies: runs the same on iPad and desktop.

pub mod bake;
pub mod bricks;
pub mod cage;
pub mod demo;
pub mod edges;
pub mod export;
pub mod fingerprint;
pub mod history;
pub mod mesh;
pub mod poly;
pub mod program;
pub mod scene;
pub mod tape;

pub use glam;
pub use history::History;
pub use program::{compile, compile_set, compile_single, Program};
pub use scene::*;

use glam::Vec3;

pub fn visible_chain(scene: &Scene, id: NodeId) -> bool {
    scene.node(id).map(|n| n.visible).unwrap_or(false)
        && scene.ancestors(id).iter().all(|a| scene.nodes[a].visible)
}

/// Which shape owns the surface at world point `p` (picking after a raycast).
pub fn pick_node(scene: &Scene, p: Vec3, tolerance: f32) -> Option<NodeId> {
    let mut best: Option<(NodeId, f32)> = None;
    for (id, n) in &scene.nodes {
        if n.shape().is_none() || !visible_chain(scene, *id) {
            continue;
        }
        let prog = compile_single(scene, *id);
        let mut d = prog.dist(p).abs();
        // cutters own the walls they carve: favour them on ties
        if n.combine.mode.is_cutter() {
            d *= 0.8;
        }
        if best.map(|(_, bd)| d < bd).unwrap_or(true) {
            best = Some((*id, d));
        }
    }
    best.filter(|(_, d)| *d <= tolerance).map(|(id, _)| id)
}

#[cfg(test)]
mod tests {
    use super::*;
    use glam::{Quat, Vec3};

    fn one(shape: Shape, pos: Vec3) -> Scene {
        let mut s = Scene::new();
        let r = s.root;
        s.add(r, NodeSpec::shape("a", shape).at(pos));
        s
    }

    #[test]
    fn sphere_distance() {
        let mut sh = Shape::new(PrimKind::Sphere);
        sh.size = Vec3::splat(10.0);
        let p = compile(&one(sh, Vec3::ZERO));
        assert!((p.dist(Vec3::ZERO) + 10.0).abs() < 1e-3);
        assert!((p.dist(Vec3::new(20.0, 0.0, 0.0)) - 10.0).abs() < 1e-3);
    }

    #[test]
    fn shell_hollows_inside() {
        // box half 10, wall 2 mm inside: the outer face stays at 10
        let mut sh = Shape::new(PrimKind::Box);
        sh.shell = 2.0;
        let p = compile(&one(sh, Vec3::ZERO));
        assert!((p.dist(Vec3::new(12.0, 0.0, 0.0)) - 2.0).abs() < 1e-3, "outer face unchanged");
        assert!(p.dist(Vec3::new(9.0, 0.0, 0.0)) < 0.0, "inside the wall");
        assert!((p.dist(Vec3::new(7.0, 0.0, 0.0)) - 1.0).abs() < 1e-3, "cavity, 1 mm from the wall");
        assert!(p.dist(Vec3::ZERO) > 0.0, "hollow centre");
    }

    #[test]
    fn transform_and_scale() {
        let mut s = Scene::new();
        let r = s.root;
        let id = s.add(r, NodeSpec::shape("b", Shape::new(PrimKind::Box)).at(Vec3::new(50.0, 0.0, 0.0)));
        s.node_mut(id).unwrap().transform.scale = 2.0;
        s.node_mut(id).unwrap().transform.rot = Quat::from_rotation_y(0.7);
        let p = compile(&s);
        assert!(p.dist(Vec3::new(50.0, 0.0, 0.0)) < -10.0);
        // box half-size 10 scaled ×2 → top face at y = 20
        assert!((p.dist(Vec3::new(50.0, 25.0, 0.0)) - 5.0).abs() < 1e-3);
    }

    #[test]
    fn carve_makes_a_hole() {
        let mut s = Scene::new();
        let r = s.root;
        s.add(r, NodeSpec::shape("block", Shape::new(PrimKind::Box)));
        let mut c = Shape::new(PrimKind::Cylinder);
        c.size = Vec3::new(3.0, 20.0, 0.0);
        s.add(r, NodeSpec::shape("hole", c).mode(CombineMode::Carve).mat(3));
        let p = compile(&s);
        assert!(p.dist(Vec3::ZERO) > 0.0, "centre is carved");
        assert!(p.dist(Vec3::new(6.0, 0.0, 0.0)) < 0.0, "rest is solid");
        // the carved wall takes the cutter's material
        let (_, m) = p.eval(Vec3::new(3.0, 0.0, 0.0));
        assert_eq!(m, 3);
    }

    #[test]
    fn radial_and_linear_repeat() {
        let mut s = Scene::new();
        let r = s.root;
        let mut sh = Shape::new(PrimKind::Sphere);
        sh.size = Vec3::splat(2.0);
        s.add(
            r,
            NodeSpec::shape("dot", sh.clone())
                .at(Vec3::new(0.0, 0.0, 10.0))
                .repeat(Repeat::Radial { count: 4, axis: Axis::Y }),
        );
        s.add(
            r,
            NodeSpec::shape("row", sh)
                .at(Vec3::new(0.0, 30.0, 0.0))
                .repeat(Repeat::Linear { count: 3, step: Vec3::new(10.0, 0.0, 0.0) }),
        );
        let p = compile(&s);
        for q in [Vec3::new(0.0, 0.0, 10.0), Vec3::new(10.0, 0.0, 0.0), Vec3::new(0.0, 0.0, -10.0), Vec3::new(-10.0, 0.0, 0.0)] {
            assert!(p.dist(q) < -1.9, "radial copy at {q}");
        }
        assert!(p.dist(Vec3::new(7.07, 0.0, 7.07)) > 0.0);
        for x in [0.0, 10.0, 20.0] {
            assert!(p.dist(Vec3::new(x, 30.0, 0.0)) < -1.9);
        }
        assert!(p.dist(Vec3::new(30.0, 30.0, 0.0)) > 0.0, "only 3 copies");
    }

    #[test]
    fn local_junction_fillet_only_near_its_curve() {
        // a post on a plate: a fillet zone on the +X side of the junction
        // only. Near it the inner corner is filled, on the -X side it stays sharp.
        let mut s = Scene::new();
        let r = s.root;
        let mut plate = Shape::new(PrimKind::Box);
        plate.size = Vec3::new(30.0, 2.0, 30.0);
        s.add(r, NodeSpec::shape("plate", plate));
        let mut post = Shape::new(PrimKind::Box);
        post.size = Vec3::new(5.0, 10.0, 5.0);
        let id = s.add(r, NodeSpec::shape("post", post).at(Vec3::new(0.0, 12.0, 0.0)));
        // (in the post's own frame: it sits at y = 12)
        let zone = scene::BlendZone::from_curve(3.0, &[Vec3::new(5.0, -10.0, -5.0), Vec3::new(5.0, -10.0, 5.0)]);
        s.nodes.get_mut(&id).unwrap().blend_zones.push(zone);
        let p = compile(&s);
        // the inner corner, 0.4 mm out from the wall and the plate
        let near = p.dist(Vec3::new(5.4, 2.4, 0.0));
        let far = p.dist(Vec3::new(-5.4, 2.4, 0.0));
        assert!(near < 0.0, "fillet near the zone: {near}");
        assert!(far > 0.0, "sharp away from it: {far}");
        // the f64 bake interpreter agrees
        let f = bake::field::Field::new(&p);
        assert!((f.eval(glam::DVec3::new(5.4, 2.4, 0.0)).d - near as f64).abs() < 1e-3);
        // the fillet follows the post when it moves
        s.nodes.get_mut(&id).unwrap().transform.pos.x += 3.0;
        let p = compile(&s);
        assert!(p.dist(Vec3::new(8.4, 2.4, 0.0)) < 0.0, "moved with the post");
    }

    #[test]
    fn radial_repeat_starts_where_the_shape_is() {
        // a shape at any angle around the axis: the copies start on it
        let mut s = Scene::new();
        let r = s.root;
        let mut sh = Shape::new(PrimKind::Sphere);
        sh.size = Vec3::splat(2.0);
        let a0 = 0.7f32;
        s.add(r, NodeSpec::shape("dot", sh).at(Vec3::new(18.0 * a0.sin(), 0.0, 18.0 * a0.cos())).repeat(Repeat::Radial { count: 6, axis: Axis::Y }));
        let p = compile(&s);
        for k in 0..6 {
            let a = a0 + k as f32 * std::f32::consts::TAU / 6.0;
            let q = Vec3::new(18.0 * a.sin(), 0.0, 18.0 * a.cos());
            assert!(p.dist(q) < -1.9, "copy {k} at {q}");
        }
        let mid = a0 + std::f32::consts::TAU / 12.0;
        assert!(p.dist(Vec3::new(18.0 * mid.sin(), 0.0, 18.0 * mid.cos())) > 0.0);
    }

    #[test]
    fn linear_repeat_of_a_group_made_from_the_tree() {
        // group at the origin, content at y = 46: copies at 46 and 70
        let mut s = Scene::new();
        let r = s.root;
        let g = s.add(r, NodeSpec::group("g", false).repeat(Repeat::Linear { count: 2, step: Vec3::new(0.0, 24.0, 0.0) }));
        let mut sh = Shape::new(PrimKind::Sphere);
        sh.size = Vec3::splat(3.0);
        s.add(g, NodeSpec::shape("s", sh).at(Vec3::new(0.0, 46.0, 20.0)));
        let p = compile(&s);
        assert!(p.dist(Vec3::new(0.0, 46.0, 20.0)) < -2.9);
        assert!(p.dist(Vec3::new(0.0, 70.0, 20.0)) < -2.9);
        assert!(p.dist(Vec3::new(0.0, 22.0, 20.0)) > 0.0);
    }

    #[test]
    fn mirror_and_groups() {
        let mut s = Scene::new();
        let r = s.root;
        let g = s.add(r, NodeSpec::group("g", true).mirror(Mirror { x: true, y: false, z: false }));
        let mut sh = Shape::new(PrimKind::Sphere);
        sh.size = Vec3::splat(3.0);
        s.add(g, NodeSpec::shape("s", sh).at(Vec3::new(10.0, 0.0, 0.0)));
        let p = compile(&s);
        assert!(p.dist(Vec3::new(-10.0, 0.0, 0.0)) < -2.9);
    }

    #[test]
    fn a_mirrored_row_has_every_copy_on_both_sides() {
        // a row along the mirror's own axis: all four copies on each side
        let mut s = Scene::new();
        let r = s.root;
        let mut sh = Shape::new(PrimKind::Sphere);
        sh.size = Vec3::splat(3.0);
        s.add(
            r,
            NodeSpec::shape("s", sh)
                .at(Vec3::new(100.0, 0.0, 0.0))
                .repeat(Repeat::Linear { count: 4, step: Vec3::new(20.0, 0.0, 0.0) })
                .mirror(Mirror { x: true, y: false, z: false }),
        );
        let p = compile(&s);
        for k in 0..4 {
            let x = 100.0 + 20.0 * k as f32;
            assert!(p.dist(Vec3::new(x, 0.0, 0.0)) < -2.9, "copy {k}");
            assert!(p.dist(Vec3::new(-x, 0.0, 0.0)) < -2.9, "mirrored copy {k}");
        }
        assert!(p.dist(Vec3::new(-190.0, 0.0, 0.0)) > 0.0);
        assert!(p.dist(Vec3::new(-80.0, 0.0, 0.0)) > 0.0);
    }

    #[test]
    fn a_shape_on_the_far_side_of_its_mirror() {
        let mut s = Scene::new();
        let r = s.root;
        let mut sh = Shape::new(PrimKind::Sphere);
        sh.size = Vec3::splat(3.0);
        s.add(r, NodeSpec::shape("s", sh).at(Vec3::new(-10.0, 0.0, 0.0)).mirror(Mirror { x: true, y: false, z: false }));
        let p = compile(&s);
        assert!(p.dist(Vec3::new(-10.0, 0.0, 0.0)) < -2.9, "itself");
        assert!(p.dist(Vec3::new(10.0, 0.0, 0.0)) < -2.9, "its image");
    }

    #[test]
    fn groove_cuts_a_line() {
        let mut s = Scene::new();
        let r = s.root;
        let mut b = Shape::new(PrimKind::Box);
        b.size = Vec3::new(20.0, 10.0, 10.0);
        s.add(r, NodeSpec::shape("slab", b));
        let mut plane = Shape::new(PrimKind::Box);
        plane.size = Vec3::new(0.05, 30.0, 30.0);
        s.add(r, NodeSpec::shape("g", plane).mode(CombineMode::Groove).groove(2.0, 1.0));
        let p = compile(&s);
        // on the top face, at the plane: groove 2 mm deep
        assert!(p.dist(Vec3::new(0.0, 9.0, 0.0)) > 0.0);
        assert!(p.dist(Vec3::new(5.0, 9.0, 0.0)) < 0.0);
    }

    #[test]
    fn profile_extrusion() {
        let mut sh = Shape::new(PrimKind::Profile);
        sh.size = Vec3::new(0.0, 0.0, 3.0);
        sh.profile = Some(Profile {
            points: [(0.0, 0.0), (20.0, 0.0), (20.0, 10.0), (0.0, 10.0)]
                .iter()
                .map(|(x, y)| ProfilePoint::new(glam::Vec2::new(*x, *y)))
                .collect(),
            mode: ProfileMode::Extrude,
        });
        let p = compile(&one(sh, Vec3::ZERO));
        assert!(p.dist(Vec3::new(10.0, 5.0, 0.0)) < -2.9);
        assert!((p.dist(Vec3::new(10.0, 5.0, 5.0)) - 2.0).abs() < 1e-3);
        assert!(p.dist(Vec3::new(25.0, 5.0, 0.0)) > 4.9);
    }

    fn profile_of(pts: &[(f32, f32, bool, f32)], mode: ProfileMode, half: f32) -> Shape {
        let mut sh = Shape::new(PrimKind::Profile);
        sh.size = Vec3::new(0.0, 0.0, half);
        sh.profile = Some(Profile {
            points: pts.iter().map(|(x, y, s, r)| ProfilePoint { pos: glam::Vec2::new(*x, *y), smooth: *s, radius: *r }).collect(),
            mode,
        });
        sh
    }

    #[test]
    fn profile_corners_filleted_and_chamfered_exactly() {
        // a 20 × 20 square: corner (10, 10) rounded r 4, (−10, 10)
        // chamfered 3, the other two sharp
        let sq = [(-10.0, -10.0, false, 0.0), (10.0, -10.0, false, 0.0), (10.0, 10.0, false, 4.0), (-10.0, 10.0, false, -3.0)];
        let p = compile(&one(profile_of(&sq, ProfileMode::Extrude, 50.0), Vec3::ZERO));
        // the fillet's centre (6, 6): a point out on its diagonal is
        // (dist to centre − 4) away
        let q = Vec3::new(10.0, 10.0, 0.0);
        let want = (q.truncate() - glam::Vec2::new(6.0, 6.0)).length() - 4.0;
        assert!((p.dist(q) - want).abs() < 1e-3, "{} vs {want}", p.dist(q));
        // inside, near the arc
        let q = Vec3::new(8.0, 8.0, 0.0);
        let want = (q.truncate() - glam::Vec2::new(6.0, 6.0)).length() - 4.0;
        assert!((p.dist(q) - want).abs() < 1e-3, "{} vs {want}", p.dist(q));
        // between the arc and its chord: outside
        assert!(p.dist(Vec3::new(9.5, 9.5, 0.0)) > 0.0);
        assert!(p.dist(Vec3::new(8.5, 8.5, 0.0)) < 0.0);
        // the chamfer: the line from (−7, 10) to (−10, 7)
        let q = Vec3::new(-10.0, 10.0, 0.0);
        assert!((p.dist(q) - 3.0 * std::f32::consts::FRAC_1_SQRT_2 * 1.0).abs() < 1e-3, "{}", p.dist(q));
        // a sharp corner stays sharp
        assert!((p.dist(Vec3::new(10.0, -10.0, 0.0))).abs() < 1e-4);
        // at the side's middle, exactly on it
        assert!(p.dist(Vec3::new(0.0, -10.0, 0.0)).abs() < 1e-4);
        assert!((p.dist(Vec3::ZERO) + 10.0).abs() < 1e-3);
    }

    #[test]
    fn profile_curve_points_follow_their_bezier() {
        // a triangle whose top is a curve point: the curve from (−5, 5) to
        // (5, 5) through (0, 7.5) (the Bézier's middle)
        let tri = [(-10.0, 0.0, false, 0.0), (10.0, 0.0, false, 0.0), (0.0, 10.0, true, 0.0)];
        let p = compile(&one(profile_of(&tri, ProfileMode::Extrude, 50.0), Vec3::ZERO));
        assert!(p.dist(Vec3::new(0.0, 7.5, 0.0)).abs() < 1e-3, "{}", p.dist(Vec3::new(0.0, 7.5, 0.0)));
        assert!(p.dist(Vec3::new(0.0, 7.4, 0.0)) < 0.0);
        assert!(p.dist(Vec3::new(0.0, 7.6, 0.0)) > 0.0);
        assert!((p.dist(Vec3::new(0.0, 9.5, 0.0)) - 2.0).abs() < 1e-3, "{}", p.dist(Vec3::new(0.0, 9.5, 0.0)));
        // the curve's other points against a fine sampling of it
        for q in [glam::Vec2::new(-3.0, 8.0), glam::Vec2::new(4.0, 4.0), glam::Vec2::new(7.0, 9.0), glam::Vec2::new(-2.0, 6.0)] {
            let (a, c, b) = (glam::Vec2::new(-5.0, 5.0), glam::Vec2::new(0.0, 10.0), glam::Vec2::new(5.0, 5.0));
            let near = (0..=2000).map(|i| { let t = i as f32 / 2000.0; (a * (1.0 - t) * (1.0 - t) + c * 2.0 * t * (1.0 - t) + b * t * t - q).length() }).fold(f32::MAX, f32::min);
            let d = p.dist(q.extend(0.0)).abs();
            // the straight sides may be nearer
            assert!(d <= near + 1e-3, "{q}: {d} vs {near}");
        }
    }

    #[test]
    fn profile_revolved_round_its_axis() {
        // a 20 × 20 square beside the axis, its two outer corners rounded
        // at their most (half of each side): a half disc of radius 10
        // round (10, 0) on the outside, turned round Y
        let half = [(0.0, -10.0, false, 0.0), (20.0, -10.0, false, 10.0), (20.0, 10.0, false, 10.0), (0.0, 10.0, false, 0.0)];
        let p = compile(&one(profile_of(&half, ProfileMode::Revolve, 0.0), Vec3::ZERO));
        for (a, turn) in [(0.0f32, 0.0f32), (0.7, 1.0), (-1.1, 2.5)] {
            let q = glam::Vec2::new(10.0, 0.0) + glam::Vec2::new(a.cos(), a.sin()) * 14.0;
            let w = Vec3::new(q.x * turn.cos(), q.y, q.x * turn.sin());
            assert!((p.dist(w) - 4.0).abs() < 1e-3, "{a} {turn}: {}", p.dist(w));
        }
    }

    #[test]
    fn polyhedron_is_its_hull() {
        let mut sh = Shape::new(PrimKind::Poly);
        let p = compile(&one(sh.clone(), Vec3::ZERO));
        assert!((p.dist(Vec3::new(13.0, 0.0, 0.0)) - 3.0).abs() < 1e-4);
        assert!((p.dist(Vec3::ZERO) + 10.0).abs() < 1e-4);
        // a top corner pulled up: the top leans
        sh.points[0] = Vec3::new(10.0, 20.0, 10.0);
        let p = compile(&one(sh.clone(), Vec3::ZERO));
        assert!(p.dist(Vec3::new(8.0, 15.0, 8.0)) < 0.0);
        assert!(p.dist(Vec3::new(-8.0, 15.0, -8.0)) > 0.0);
        let (lo, hi) = sh.local_bounds();
        assert!(hi.y >= 20.0 && lo.y <= -10.0);
        // flat points: nothing drawn
        sh.points = vec![Vec3::ZERO, Vec3::X, Vec3::Z];
        let p = compile(&one(sh, Vec3::ZERO));
        assert!(p.dist(Vec3::ZERO) > 1e3);
    }

    #[test]
    fn grenade_compiles_and_is_hit_from_the_front() {
        let s = demo::grenade();
        let p = compile(&s);
        assert!(p.prim_count > 20, "prims: {}", p.prim_count);
        let (lo, hi) = s.bounds();
        assert!(lo.y < 10.0 && hi.y > 140.0, "bounds {lo} {hi}");
        assert!(lo.y > -2.0, "nothing below the ground: {lo}");
        let t = p.raycast(Vec3::new(0.0, 46.0, 300.0), -Vec3::Z, 600.0).expect("hit");
        // front boss surface ~ z = 33
        let z = 300.0 - t;
        assert!(z > 28.0 && z < 36.0, "front hit at z={z}");
        // picking at the screw finds a screw-related node
        let hit = Vec3::new(0.0, 46.0, z);
        let id = pick_node(&s, hit, 2.0).expect("picked");
        let name = &s.node(id).unwrap().name;
        assert!(["Vis", "Fente", "Logement vis", "Bossage"].contains(&name.as_str()), "picked {name}");
    }

    #[test]
    fn json_round_trip_and_history() {
        let mut s = demo::grenade();
        let json = s.to_json();
        let back = Scene::from_json(&json).unwrap();
        assert_eq!(back, s);
        let mut h = History::new();
        h.record("suppr", &s);
        let first = s.rows()[0].0;
        s.remove(first);
        assert_ne!(s, back);
        h.undo(&mut s);
        assert_eq!(s, back);
        h.redo(&mut s);
        assert_ne!(s, back);
    }

    #[test]
    fn duplicate_and_reparent() {
        let mut s = demo::grenade();
        let n0 = s.nodes.len();
        let corps = s.rows()[0].0;
        let copy = s.duplicate(corps).unwrap();
        assert!(s.nodes.len() > n0 + 5);
        let head = s.rows().iter().find(|(id, _)| s.node(*id).unwrap().name == "Tête").unwrap().0;
        s.reparent(copy, head, 0);
        assert_eq!(s.parent_of(copy), Some(head));
        s.reparent(head, copy, 0); // would create a cycle: refused
        assert_eq!(s.parent_of(head), Some(s.root));
    }

    #[test]
    fn mesh_sphere_is_closed_and_accurate() {
        let mut sh = Shape::new(PrimKind::Sphere);
        sh.size = Vec3::splat(10.0);
        let p = compile(&one(sh, Vec3::ZERO));
        let m = mesh::dual_contour(&p, Vec3::splat(-10.0), Vec3::splat(10.0), 1.0);
        assert!(m.triangle_count() > 500);
        for v in &m.positions {
            assert!((v.length() - 10.0).abs() < 0.15, "vertex off surface: {}", v.length());
        }
        // closed: every edge used exactly twice
        let mut edges = std::collections::HashMap::new();
        for t in m.indices.chunks(3) {
            for (a, b) in [(t[0], t[1]), (t[1], t[2]), (t[2], t[0])] {
                *edges.entry((a.min(b), a.max(b))).or_insert(0) += 1;
            }
        }
        assert!(edges.values().all(|c| *c == 2), "mesh not closed");
        // outward winding
        let t = &m.indices[0..3];
        let (a, b, c) = (m.positions[t[0] as usize], m.positions[t[1] as usize], m.positions[t[2] as usize]);
        assert!((b - a).cross(c - a).dot(a) > 0.0, "inward winding");
    }

    /// A ball with a tube carved in it (Romain's iPad, 22 nov.: the rim
    /// jagged): the mesh closed, on the surface, no spike off the rim.
    fn carved_ball(blend: f32) -> (Program, mesh::Mesh) {
        let mut s = Scene::new();
        let r = s.root;
        let mut ball = Shape::new(PrimKind::Sphere);
        ball.size = Vec3::splat(30.0);
        s.add(r, NodeSpec::shape("ball", ball));
        let mut hole = Shape::new(PrimKind::Cylinder);
        hole.size = Vec3::new(17.0, 14.0, 0.0);
        let u = Vec3::new(0.35, 0.3, 1.0).normalize();
        s.add(r, NodeSpec::shape("hole", hole).at(u * 28.0).rot(glam::Quat::from_rotation_arc(Vec3::Y, u)).mode(CombineMode::Carve).blend(blend));
        let p = compile(&s);
        let (lo, hi) = s.bounds();
        let m = mesh::dual_contour(&p, lo, hi, (hi - lo).length() / 200.0);
        (p, m)
    }

    /// Triangles whose middle is off the surface (cut across a crease) and
    /// how far the vertices are off it.
    fn across(p: &Program, m: &mesh::Mesh) -> (usize, f32) {
        let cut = m
            .indices
            .chunks(3)
            .filter(|t| {
                let c = (m.positions[t[0] as usize] + m.positions[t[1] as usize] + m.positions[t[2] as usize]) / 3.0;
                p.dist(c).abs() > 0.05
            })
            .count();
        let off = m.positions.iter().map(|v| p.dist(*v).abs()).fold(0f32, f32::max);
        (cut, off)
    }

    #[test]
    fn carved_ball_rim_is_clean() {
        // before 22 nov.: 118 and 5 triangles across, vertices 0.21 off
        for (blend, most) in [(0.0, 30), (2.0, 4)] {
            let (p, m) = carved_ball(blend);
            let (cut, off) = across(&p, &m);
            eprintln!("blend {blend}: {} triangles, {cut} across, off {off:.4}", m.triangle_count());
            assert!(cut <= most, "blend {blend}: {cut} triangles across the rim");
            assert!(off < 0.1, "blend {blend}: a vertex {off} off the surface");
        }
    }

    #[test]
    fn mesh_box_keeps_sharp_corners() {
        let p = compile(&one(Shape::new(PrimKind::Box), Vec3::new(0.3, 0.2, 0.1)));
        let m = mesh::dual_contour(&p, Vec3::splat(-11.0), Vec3::splat(11.0), 1.3);
        let corner = Vec3::new(10.3, 10.2, 10.1);
        let best = m.positions.iter().map(|v| v.distance(corner)).fold(f32::MAX, f32::min);
        assert!(best < 0.05, "corner rounded off by {best}");
    }

    #[test]
    fn glb_and_obj_export() {
        let s = demo::starter();
        let p = compile(&s);
        let (lo, hi) = s.bounds();
        let m = mesh::dual_contour(&p, lo, hi, 2.0);
        let glb = export::to_glb(&m, &s.materials, "bloc");
        assert_eq!(&glb[0..4], b"glTF");
        assert_eq!(u32::from_le_bytes(glb[8..12].try_into().unwrap()) as usize, glb.len());
        let obj = export::to_obj(&m, &s.materials, "bloc");
        assert!(obj.lines().filter(|l| l.starts_with("f ")).count() == m.triangle_count());
    }

    #[test]
    fn overlapping_radial_copies_have_no_seam() {
        // spheres larger than their sector: the neighbour copy must be seen
        let mut s = Scene::new();
        let r = s.root;
        let mut sp = Shape::new(PrimKind::Sphere);
        sp.size = Vec3::splat(9.0);
        s.add(r, NodeSpec::shape("s", sp).at(Vec3::new(0.0, 0.0, 10.0)).repeat(Repeat::Radial { count: 4, axis: Axis::Y }));
        let p = compile(&s);
        let a = std::f32::consts::FRAC_PI_4;
        for rad in [6.0f32, 8.0, 10.0] {
            let d1 = p.dist(Vec3::new(rad * (a + 1e-3).sin(), 0.0, rad * (a + 1e-3).cos()));
            let d2 = p.dist(Vec3::new(rad * (a - 1e-3).sin(), 0.0, rad * (a - 1e-3).cos()));
            assert!((d1 - d2).abs() < 0.05, "seam at r={rad}: {d1} vs {d2}");
        }
    }

    fn bake_ok(s: &Scene) -> bake::Baked {
        let b = bake::bake_blocking(s, bake::Quality::Standard).expect("bake par lignes");
        assert!(!b.faces.is_empty());
        assert_eq!(b.stats.open_edges + b.stats.nonmanifold_edges, 0, "seams left open");
        assert_eq!(b.stats.quads, b.faces.len(), "not all quads");
        assert!(b.stats.mean_dev < 0.02, "mean deviation {}", b.stats.mean_dev);
        b
    }

    /// A plate with a round hole through it, and one rounded edge.
    fn plate_with_hole() -> Scene {
        let mut s = Scene::new();
        let r = s.root;
        let mut b = Shape::new(PrimKind::Box);
        b.size = Vec3::new(20.0, 10.0, 20.0);
        b.set_edge(4, 3.0);
        s.add(r, NodeSpec::shape("Plaque", b).at(Vec3::new(0.0, 10.0, 0.0)));
        let mut c = Shape::new(PrimKind::Cylinder);
        c.size = Vec3::new(6.0, 14.0, 0.0);
        s.add(r, NodeSpec::shape("Trou", c).at(Vec3::new(0.0, 10.0, 0.0)).mode(CombineMode::Carve));
        s
    }

    #[test]
    fn bake_plate_with_hole_is_closed_all_quads() {
        let s = plate_with_hole();
        let out = bake_ok(&s);
        // fillet strips first, then the fill paths
        assert!(out.faces.iter().any(|f| f.patch == bake::P_FILLET));
        assert!(out.faces.iter().any(|f| f.patch == bake::P_FILL));
        // OBJ keeps the polygons, GLB is triangulated
        let obj = out.to_obj(&s.materials, "t");
        assert_eq!(obj.lines().filter(|l| l.starts_with("f ")).count(), out.faces.len());
        let mesh = out.to_mesh();
        assert_eq!(mesh.triangle_count(), out.triangle_count());
    }

    #[test]
    fn bake_romain_scenes() {
        for (name, json) in [("coin", include_str!("../examples/scenes/romain-coin.forme")), ("arêtes", include_str!("../examples/scenes/romain-aretes.forme"))] {
            let s = Scene::from_json(json).expect(name);
            let out = bake_ok(&s);
            assert!(out.faces.iter().any(|f| f.patch == bake::P_FILLET), "{name}: no fillet strip");
        }
    }

    #[test]
    fn bake_blind_round_hole() {
        // Romain's scene of 10 nov: a blind round hole (o-grid floor) next to
        // a notch with a concave fillet, and a fin with a 3.1 mm junction blend
        let mut s = Scene::from_json(include_str!("../examples/scenes/romain-cylindre.forme")).expect("scène");
        let b = bake_ok(&s);
        assert!(b.faces.iter().filter(|f| f.patch == bake::P_FILLET).count() > 0, "no fillet strip");
        let ids: Vec<_> = s.nodes.keys().copied().collect();
        for id in ids {
            if let Some(n) = s.node_mut(id) {
                n.combine.blend = 0.0;
            }
        }
        bake_ok(&s);
    }

    #[test]
    fn bake_boss_close_to_face_edge() {
        // Romain's scene of 10 nov: a standing cylinder with a 2.8 mm junction
        // blend, 1.7 mm from the front edge, next to a notch: the hook square
        // around the blend rests on the face boundary (diagonals to the edge)
        let s = Scene::from_json(include_str!("../examples/scenes/romain-bossage.forme")).expect("scène");
        let b = bake_ok(&s);
        assert!(b.faces.iter().any(|f| f.patch == bake::P_FILLET), "no fillet strip");
    }

    #[test]
    fn bake_junction_blend_box_on_face() {
        // a fin standing on a block, joined by a smooth union (blend): strips
        // along the four walls, corners split in three quads
        let mut s = Scene::new();
        let r = s.root;
        let mut b = Shape::new(PrimKind::Box);
        b.size = Vec3::new(10.0, 5.0, 10.0);
        s.add(r, NodeSpec::shape("Socle", b).at(Vec3::new(0.0, 5.0, 0.0)));
        let mut c = Shape::new(PrimKind::Box);
        c.size = Vec3::new(2.0, 5.0, 4.0);
        let id = s.add(r, NodeSpec::shape("Ailette", c).at(Vec3::new(0.0, 12.0, 0.0)).blend(2.0));
        bake_ok(&s);
        // carving with a blend is not handled yet: a reason, no mesh
        s.node_mut(id).unwrap().combine.mode = CombineMode::Carve;
        assert!(bake::bake_blocking(&s, bake::Quality::Standard).is_err());
    }

    #[test]
    fn bake_junction_blend_cylinder_on_face() {
        // a round boss standing on a block with a blend: a ring of rows
        // around it, in two halves like its wall
        let mut s = Scene::new();
        let r = s.root;
        let mut b = Shape::new(PrimKind::Box);
        b.size = Vec3::new(10.0, 5.0, 10.0);
        s.add(r, NodeSpec::shape("Socle", b).at(Vec3::new(0.0, 5.0, 0.0)));
        let mut c = Shape::new(PrimKind::Cylinder);
        c.size = Vec3::new(3.0, 2.5, 0.0);
        s.add(r, NodeSpec::shape("Bossage", c).at(Vec3::new(0.0, 12.0, 0.0)).blend(2.0));
        let b = bake_ok(&s);
        assert!(b.faces.iter().filter(|f| f.patch == bake::P_FILLET).count() >= 16, "no ring");
    }

    #[test]
    fn flat_loops_pass_is_optional_and_keeps_the_mesh_closed() {
        let s = plate_with_hole();
        let out = bake_ok(&s);
        // off by default: the bake itself never runs it
        assert_eq!(out.stats.flat_loops, 0);
        let d = bake::decimate::dissolve_flat_loops(&s, &out, bake::decimate::FLAT_LOOPS_DEG, 2);
        assert!(d.faces.len() <= out.faces.len());
        assert_eq!(d.stats.faces_before_flat, out.faces.len());
        assert_eq!(d.stats.open_edges + d.stats.nonmanifold_edges, 0, "pass opened the mesh");
        assert_eq!(d.stats.quads, d.faces.len());
    }

    #[test]
    fn bake_says_why_instead_of_a_fallback_mesh() {
        // a groove: not handled by the bake yet, no mesh at all
        let mut s = Scene::new();
        let r = s.root;
        let mut b = Shape::new(PrimKind::Box);
        b.size = Vec3::new(10.0, 6.0, 10.0);
        s.add(r, NodeSpec::shape("b", b));
        let mut g = Shape::new(PrimKind::Box);
        g.size = Vec3::new(0.1, 10.0, 14.0);
        s.add(r, NodeSpec::shape("g", g).at(Vec3::new(0.0, 6.0, 0.0)).mode(CombineMode::Groove).groove(1.2, 0.9));
        let why = bake::bake_blocking(&s, bake::Quality::Standard).expect_err("groove baked");
        assert!(!why.is_empty());
        // a sphere neither
        let mut s = Scene::new();
        let r = s.root;
        s.add(r, NodeSpec::shape("s", Shape::new(PrimKind::Sphere)));
        assert!(bake::bake_blocking(&s, bake::Quality::Standard).is_err());
    }
}
