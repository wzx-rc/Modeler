//! A cable: a disc swept along a smooth curve (24 nov.).
use forme_occt::Shape;

#[test]
fn cable_swept_and_capped() {
    let pts = [[0.0, 2.0, 0.0], [20.0, 8.0, 0.0], [40.0, 2.0, 10.0], [60.0, 5.0, 10.0]];
    let s = Shape::cable(&pts, 1.5).expect("a cable");
    let v = s.volume();
    // about π r² × its length (a little over 70 mm)
    let a = std::f64::consts::PI * 1.5 * 1.5;
    assert!(v > a * 60.0 && v < a * 90.0, "volume {v}");
    // two points: a straight rod
    let r = Shape::cable(&[[0.0, 0.0, 0.0], [0.0, 0.0, 30.0]], 2.0).expect("a rod");
    let v = r.volume();
    assert!((v - std::f64::consts::PI * 4.0 * 30.0).abs() < 1.0, "rod volume {v}");
    // a turn tighter than its radius: refused
    let bad = Shape::cable(&[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 0.0, 1.0], [0.0, 0.0, 1.0]], 3.0);
    assert!(bad.is_err());
}

/// The two pipes of the truck scene (18 Dec.): spines as the kernel samples
/// them, one with a straight run and a bend in one plane. Their tubes must
/// mesh in a moment (the first never ended, the second took 30 s and
/// 144 000 triangles: the sweep's frame spun round the curve where it runs
/// straight, so the surface's lines wound round the tube).
#[test]
fn cables_with_straight_runs_are_meshed() {
    let pipes: [&[[f64; 3]]; 2] = [&[[610.000, 3250.000, 568.000], [610.000, 3427.097, 571.342], [610.000, 3604.193, 574.685], [610.000, 3780.000, 568.000], [610.000, 3874.452, 558.301], [610.000, 3967.614, 538.575], [610.000, 4040.000, 500.000], [610.000, 4066.152, 446.030], [610.000, 4071.528, 373.210], [610.000, 4072.000, 300.000], [608.614, 4075.269, 150.183], [607.229, 4073.635, -0.024], [610.000, 4072.000, -150.000], [617.229, 4072.000, -240.153], [628.614, 4072.000, -330.077], [640.000, 4072.000, -420.000]], &[[-610.000, 4072.000, 420.000], [-582.193, 4080.552, 295.676], [-554.387, 4089.104, 171.352], [-520.000, 4072.000, 60.000], [-473.632, 4004.999, -16.575], [-420.684, 3912.342, -80.178], [-380.000, 3850.000, -160.000], [-351.564, 3829.276, -332.190], [-335.392, 3838.867, -520.599], [-300.000, 3850.000, -700.000], [-259.480, 3852.306, -766.006], [-199.740, 3856.153, -823.003], [-140.000, 3860.000, -880.000]]];
    for (i, pts) in pipes.iter().enumerate() {
        let t0 = std::time::Instant::now();
        let s = Shape::cable(pts, 46.0).expect("a cable");
        let made = t0.elapsed();
        let topo = s.topo(0.02, 0.2).expect("its mesh");
        let n = topo.triangles.len();
        eprintln!("pipe {}: {} faces, {} triangles, made in {:.2?}, meshed in {:.2?}", i + 1, topo.faces.len(), n, made, t0.elapsed() - made);
        assert!(n < 60_000 && t0.elapsed().as_secs_f64() < 10.0, "pipe {}: {n} triangles in {:.1?}", i + 1, t0.elapsed());
        // a tube: its volume is its section times its length
        let len: f64 = pts.windows(2).map(|w| ((w[1][0] - w[0][0]).powi(2) + (w[1][1] - w[0][1]).powi(2) + (w[1][2] - w[0][2]).powi(2)).sqrt()).sum();
        let want = std::f64::consts::PI * 46.0 * 46.0 * len;
        let v = s.volume();
        assert!((v - want).abs() < 0.02 * want, "pipe {}: volume {v}, a tube of its length {want}", i + 1);
    }
}
