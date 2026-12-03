//! Forme Poly's engine (Romain, 3 Dec. 2026: "un moteur polygonal très
//! robuste… des booléens dans tous les sens et que ça tienne… tout puisse
//! fonctionner en n-gon"). Faces are n-gons with holes and stable ids;
//! booleans go through Manifold; bevel, extrude, inset and multicut work on
//! the n-gons directly.

pub mod mesh;
pub mod tess;
pub mod boolean;
pub mod bevel;
pub mod ops;
pub mod edit;

pub use boolean::{boolean, Op};
pub use mesh::{check, Face, Mesh, Report};
