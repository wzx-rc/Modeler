//! The scene: objects, each a base mesh with live modifiers (booleans by
//! other objects, then one bevel), evaluated into the mesh on screen.
//!
//! The modifiers name what they act on by face ids (an edge is the pair of
//! ids of its two faces), so moving a boolean's tool or changing the base
//! evaluates again and the bevel still finds its edges: the ids are what
//! Maya's and Max's cores lose (Romain, 3 Dec.: "il est incapable d'avoir
//! des modifieurs ou de maintenir l'historique des ID").

use forme_poly::bevel::{bevel, BevelOptions};
use forme_poly::mesh::{ekey, Mesh};
use forme_poly::{boolean, Op};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct BoolMod {
    pub op: Op,
    pub tool: u32,
    pub on: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct BevelMod {
    /// Each edge as the ids of its two faces (low, high).
    pub edges: Vec<(u32, u32)>,
    pub opt: BevelOptions,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Object {
    pub id: u32,
    pub name: String,
    pub base: Mesh,
    #[serde(default)]
    pub bools: Vec<BoolMod>,
    #[serde(default)]
    pub bevel: Option<BevelMod>,
    #[serde(default = "yes")]
    pub visible: bool,
    /// A boolean's tool: drawn as a wire, the object it cuts.
    #[serde(default)]
    pub tool_of: Option<u32>,
}

impl Object {
    /// Its clay colour (sRGB 0..1); a cutter is drawn as a wire.
    pub fn colour(&self) -> [f32; 3] {
        [0.50, 0.50, 0.49]
    }
}

fn yes() -> bool {
    true
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Scene {
    pub objects: Vec<Object>,
    pub next_obj: u32,
}

/// An object as evaluated: its mesh, and what went wrong.
#[derive(Clone, Debug, Default)]
pub struct Eval {
    pub mesh: Mesh,
    pub error: Option<String>,
    /// The bevel's width made (clamped) when it has one.
    pub bevel_made: Option<(f64, bool)>,
    pub ms: f64,
}

impl Scene {
    pub fn add(&mut self, name: &str, base: Mesh) -> u32 {
        self.next_obj = self.next_obj.max(1);
        let id = self.next_obj;
        self.next_obj += 1;
        let n = self.objects.iter().filter(|o| o.name.starts_with(name)).count();
        let name = if n == 0 { name.to_string() } else { format!("{name} {}", n + 1) };
        self.objects.push(Object { id, name, base, bools: vec![], bevel: None, visible: true, tool_of: None });
        id
    }

    pub fn get(&self, id: u32) -> Option<&Object> {
        self.objects.iter().find(|o| o.id == id)
    }

    pub fn get_mut(&mut self, id: u32) -> Option<&mut Object> {
        self.objects.iter_mut().find(|o| o.id == id)
    }

    /// Every object evaluated (tools first, as their users need them).
    pub fn evaluate(&self) -> HashMap<u32, Eval> {
        let mut out: HashMap<u32, Eval> = HashMap::new();
        let mut guard = 0;
        while out.len() < self.objects.len() && guard < self.objects.len() + 2 {
            guard += 1;
            for o in &self.objects {
                if out.contains_key(&o.id) {
                    continue;
                }
                // its tools done (or missing, or a loop: then left out)
                let ready = o.bools.iter().all(|b| out.contains_key(&b.tool) || self.get(b.tool).is_none() || b.tool == o.id);
                if !ready && guard <= self.objects.len() {
                    continue;
                }
                let e = self.eval_one(o, &out);
                out.insert(o.id, e);
            }
        }
        out
    }

    fn eval_one(&self, o: &Object, done: &HashMap<u32, Eval>) -> Eval {
        let t0 = std::time::Instant::now();
        let mut m = o.base.clone();
        let mut error = None;
        for b in o.bools.iter().filter(|b| b.on) {
            let Some(t) = done.get(&b.tool) else { continue };
            match boolean(&m, &t.mesh, b.op) {
                Ok(r) => m = r.mesh,
                Err(e) => {
                    error = Some(e);
                    break;
                }
            }
        }
        let mut bevel_made = None;
        if let Some(bm) = &o.bevel {
            let edges = edges_of_pairs(&m, &bm.edges);
            if !edges.is_empty() {
                match bevel(&m, &edges, bm.opt) {
                    Ok(r) => {
                        bevel_made = Some((r.width, r.clamped));
                        m = r.mesh;
                    }
                    Err(e) => error = Some(format!("bevel: {e}")),
                }
            } else {
                error = Some("bevel: its edges are gone".into());
            }
        }
        Eval { mesh: m, error, bevel_made, ms: t0.elapsed().as_secs_f64() * 1000.0 }
    }

    /// The object's evaluated mesh made its base: modifiers applied, its
    /// tools taken away (Maya's Delete History).
    pub fn collapse(&mut self, id: u32, evals: &HashMap<u32, Eval>) {
        let Some(e) = evals.get(&id) else { return };
        let tools: Vec<u32> = self.get(id).map(|o| o.bools.iter().map(|b| b.tool).collect()).unwrap_or_default();
        if let Some(o) = self.get_mut(id) {
            if o.bools.is_empty() && o.bevel.is_none() {
                return;
            }
            o.base = e.mesh.clone();
            o.bools.clear();
            o.bevel = None;
        }
        // a tool used by nothing else goes
        for t in tools {
            let used = self.objects.iter().any(|o| o.bools.iter().any(|b| b.tool == t));
            if !used {
                self.objects.retain(|o| o.id != t);
            }
        }
    }
}

/// Edges (vertex pairs) given as their faces' id pairs.
pub fn edges_of_pairs(m: &Mesh, pairs: &[(u32, u32)]) -> Vec<(u32, u32)> {
    let want: HashSet<(u32, u32)> = pairs.iter().copied().collect();
    let t = m.topo();
    let mut out = Vec::new();
    for &(a, b) in &t.edges {
        if let (Some(c), Some(d)) = (t.half.get(&(a, b)), t.half.get(&(b, a))) {
            let k = ekey(m.faces[c.face as usize].id, m.faces[d.face as usize].id);
            if want.contains(&k) {
                out.push((a, b));
            }
        }
    }
    out
}

/// Vertex-pair edges named by their faces' ids.
pub fn pairs_of_edges(m: &Mesh, edges: &[(u32, u32)]) -> Vec<(u32, u32)> {
    let t = m.topo();
    let mut out: Vec<(u32, u32)> = edges
        .iter()
        .filter_map(|&(a, b)| {
            let c = t.half.get(&(a, b))?;
            let d = t.half.get(&(b, a))?;
            Some(ekey(m.faces[c.face as usize].id, m.faces[d.face as usize].id))
        })
        .collect();
    out.sort_unstable();
    out.dedup();
    out
}
