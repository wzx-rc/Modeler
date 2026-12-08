//! Maya's selection combos, one base for every tab (Romain 8 Dec., 11 h 10:
//! "Ajoute les commandes de sélection comme Poly et ce doit être des
//! fonctions communes : rectangle, combos à la Maya"): plain replaces,
//! Shift toggles, Ctrl takes away, Ctrl + Shift adds. A click works on one
//! thing (`combo`), a rectangle on all it takes (`combo_all`).

/// One thing clicked: the one clicked ends up last when it is in (the lead).
pub fn combo<T: PartialEq + Copy>(set: &mut Vec<T>, k: T, shift: bool, ctrl: bool) {
    let has = set.contains(&k);
    set.retain(|x| *x != k);
    match (shift, ctrl) {
        (false, false) => *set = vec![k],
        (true, false) if has => {}
        (_, true) if !shift => {}
        _ => set.push(k),
    }
}

/// Several at once (a rectangle, a Raycast stroke): plain replaces with
/// them, Shift toggles each, Ctrl takes them away, Ctrl + Shift adds them.
pub fn combo_all<T: PartialEq + Copy>(set: &mut Vec<T>, got: &[T], shift: bool, ctrl: bool) {
    if !shift && !ctrl {
        set.clear();
        for k in got {
            if !set.contains(k) {
                set.push(*k);
            }
        }
        return;
    }
    for k in got {
        let has = set.contains(k);
        match (shift, ctrl) {
            (true, false) if has => set.retain(|x| x != k),
            (false, true) => set.retain(|x| x != k),
            _ if !has => set.push(*k),
            _ => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mayas_combos() {
        let mut s = vec![1, 2];
        combo(&mut s, 3, false, false);
        assert_eq!(s, vec![3]);
        combo(&mut s, 4, true, false);
        assert_eq!(s, vec![3, 4]);
        combo(&mut s, 3, true, false);
        assert_eq!(s, vec![4]);
        combo(&mut s, 4, false, true);
        assert!(s.is_empty());
        combo(&mut s, 5, true, true);
        combo(&mut s, 5, true, true);
        assert_eq!(s, vec![5]);
        let mut s = vec![1, 2];
        combo_all(&mut s, &[2, 3], true, false);
        assert_eq!(s, vec![1, 3]);
        combo_all(&mut s, &[1], false, true);
        assert_eq!(s, vec![3]);
        combo_all(&mut s, &[3, 4], true, true);
        assert_eq!(s, vec![3, 4]);
        combo_all(&mut s, &[7], false, false);
        assert_eq!(s, vec![7]);
    }
}
