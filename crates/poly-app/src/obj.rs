//! Wavefront .obj import (Maya's export): one object per group (`g` / `o`),
//! its n-gons kept as they are, points shared within a group welded.

use forme_poly::mesh::Mesh;
use glam::DVec3;

/// The groups of an .obj file, each a closed mesh if the file's was.
/// Maya writes "g default" before each group's points: groups with no face
/// are left out. A group turned inside out (its volume below zero) is
/// turned back.
pub fn parse(text: &str) -> Vec<(String, Mesh)> {
    let mut pos: Vec<DVec3> = Vec::new();
    let mut groups: Vec<(String, Vec<Vec<usize>>)> = Vec::new();
    let mut name = String::from("Mesh");
    for line in text.lines() {
        let mut it = line.split_whitespace();
        match it.next() {
            Some("v") => {
                let c: Vec<f64> = it.take(3).filter_map(|x| x.parse().ok()).collect();
                if c.len() == 3 {
                    pos.push(DVec3::new(c[0], c[1], c[2]));
                }
            }
            Some("g") | Some("o") => {
                let n = it.collect::<Vec<_>>().join(" ");
                name = if n.is_empty() { "Mesh".into() } else { n };
            }
            Some("f") => {
                let mut l = Vec::new();
                for w in it {
                    let Some(i) = w.split('/').next().and_then(|x| x.parse::<i64>().ok()) else { continue };
                    let i = if i < 0 { pos.len() as i64 + i } else { i - 1 };
                    if i >= 0 && (i as usize) < pos.len() {
                        l.push(i as usize);
                    }
                }
                if l.len() >= 3 {
                    match groups.last_mut() {
                        Some((g, fs)) if *g == name => fs.push(l),
                        _ => groups.push((name.clone(), vec![l])),
                    }
                }
            }
            _ => {}
        }
    }
    let mut out: Vec<(String, Mesh)> = Vec::new();
    for (g, fs) in groups {
        let mut m = Mesh::new();
        let mut map = std::collections::HashMap::new();
        for f in &fs {
            let l: Vec<u32> = f.iter().map(|&i| *map.entry(i).or_insert_with(|| m.add_vert(pos[i]))).collect();
            m.add_face(vec![l], 0);
        }
        let size = m.bounds().map(|(a, b)| (b - a).length()).unwrap_or(1.0).max(1e-9);
        m.weld(1e-7 * size);
        m.tidy();
        m.compact();
        if m.faces.is_empty() {
            continue;
        }
        if m.volume() < 0.0 {
            for f in &mut m.faces {
                for l in &mut f.loops {
                    l.reverse();
                }
            }
        }
        match out.iter_mut().find(|(n, _)| *n == g) {
            // a group named again further on: its faces added to the first
            Some((_, prev)) => {
                let base = prev.pos.len() as u32;
                for &p in &m.pos {
                    prev.add_vert(p);
                }
                for f in &m.faces {
                    prev.add_face(f.loops.iter().map(|l| l.iter().map(|v| v + base).collect()).collect(), f.mat);
                }
            }
            None => out.push((g, m)),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_cube_in_two_groups() {
        let t = "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0 0 1\nv 1 0 1\nv 1 1 1\nv 0 1 1\ng default\ng Box\nf 1 4 3 2\nf 5 6 7 8\nf 1 2 6 5\nf 2 3 7 6\nf 3 4 8 7\nf 4 1 5 8\ng Tri\nf 1/1/1 2/2/2 3/3/3\n";
        let g = super::parse(t);
        assert_eq!(g.len(), 2);
        assert_eq!(g[0].0, "Box");
        assert_eq!(g[0].1.faces.len(), 6);
        assert!(forme_poly::mesh::check(&g[0].1).closed());
        assert!((g[0].1.volume() - 1.0).abs() < 1e-9);
    }
}
