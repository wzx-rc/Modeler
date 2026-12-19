//! STEP export (19 Dec.): named, coloured parts that other CAD programs read.
use forme_occt::{write_step, Shape};

#[test]
fn parts_written_to_step_with_names_and_colours() {
    let a = Shape::cylinder(5.0, 10.0).expect("a cylinder");
    let b = Shape::cone(6.0, 2.0, 8.0).expect("a taper");
    let dir = std::env::temp_dir().join("forme-step-test");
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("parts.step");
    write_step(&[(&a, "Pin", Some([0.2, 0.6, 0.5])), (&b, "Taper ü", None)], path.to_str().unwrap()).expect("written");
    let text = std::fs::read_to_string(&path).unwrap();
    assert!(text.starts_with("ISO-10303-21;"), "{}", &text[..40.min(text.len())]);
    assert!(text.contains("'Pin'"), "the first part's name");
    assert!(text.contains("COLOUR_RGB"), "its colour");
    assert!(text.contains("CYLINDRICAL_SURFACE") && text.contains("CONICAL_SURFACE"), "exact surfaces");
    assert!(text.contains("SI_UNIT(.MILLI.,.METRE.)"), "millimetres");
    // nothing to write, a folder that does not exist
    assert!(write_step(&[], path.to_str().unwrap()).is_err());
    assert!(write_step(&[(&a, "Pin", None)], "/no/such/folder/x.step").is_err());
}
