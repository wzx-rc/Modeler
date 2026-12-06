//! Forme Poly's engine (Romain, 3 Dec. 2026: "un moteur polygonal très
//! robuste… des booléens dans tous les sens et que ça tienne… tout puisse
//! fonctionner en n-gon"). Faces are n-gons with holes and stable ids;
//! booleans go through Manifold; bevel, extrude, inset and multicut work on
//! the n-gons directly.

/// Maps and sets with a fixed hasher: the engine's results never depend
/// on the order a process's random hasher walks them in (the same scene
/// gave a rim bevel of 0.05 to 0.26 mm from one launch to the next, 4 déc.).
pub type Det = std::hash::BuildHasherDefault<std::hash::DefaultHasher>;
pub type HashMap<K, V> = std::collections::HashMap<K, V, Det>;
pub type HashSet<K> = std::collections::HashSet<K, Det>;

pub mod mesh;
pub mod tess;
pub mod boolean;
pub mod bevel;
pub mod ops;
pub mod edit;
pub mod maya;
pub mod tools;
pub mod history;
pub mod scene;

pub use boolean::{boolean, Op};
pub use mesh::{check, Face, Mesh, Report};
