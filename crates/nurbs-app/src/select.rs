//! Maya's selection combos, one base for every tab (Romain 8 Dec., 11 h 10:
//! "Ajoute les commandes de sélection comme Poly et ce doit être des
//! fonctions communes : rectangle, combos à la Maya"): plain replaces,
//! Shift toggles, Ctrl takes away, Ctrl + Shift adds. A click works on one
//! thing (`combo`), a rectangle on all it takes (`combo_all`).

/// What a click or a rectangle does to what is picked, by the keys held.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Combo {
    /// No key: what is taken replaces what was picked.
    Replace,
    /// Shift: in when it was out, out when it was in.
    Toggle,
    /// Ctrl: taken away.
    Remove,
    /// Ctrl + Shift: added.
    Add,
}

impl Combo {
    pub fn of(shift: bool, ctrl: bool) -> Combo {
        match (shift, ctrl) {
            (false, false) => Combo::Replace,
            (true, false) => Combo::Toggle,
            (false, true) => Combo::Remove,
            (true, true) => Combo::Add,
        }
    }

    /// One thing clicked, for things found again by place and not by `==`
    /// (the Forme tab's faces, edges and vertices): `at` is where it
    /// already sits in `set`, None when it is not picked.
    pub fn click<T>(self, set: &mut Vec<T>, at: Option<usize>, k: T) {
        match (self, at) {
            (Combo::Replace, _) => *set = vec![k],
            (Combo::Toggle | Combo::Remove, Some(i)) => {
                set.remove(i);
            }
            (Combo::Toggle | Combo::Add, None) => set.push(k),
            (Combo::Remove, None) | (Combo::Add, Some(_)) => {}
        }
    }

    /// Several linked things taken at once by a double-click (a loop, a
    /// shell): plain replaces with them, Ctrl takes them away, Shift or
    /// Ctrl + Shift adds them (the two clicks before it toggled the one
    /// clicked there and back, so a toggle here would drop it).
    pub fn linked<T>(self, set: &mut Vec<T>, got: Vec<T>, same: impl Fn(&T, &T) -> bool) {
        match self {
            Combo::Replace => {
                set.clear();
                for k in got {
                    if !set.iter().any(|x| same(x, &k)) {
                        set.push(k);
                    }
                }
            }
            Combo::Remove => set.retain(|x| !got.iter().any(|k| same(x, k))),
            Combo::Toggle | Combo::Add => {
                for k in got {
                    if !set.iter().any(|x| same(x, &k)) {
                        set.push(k);
                    }
                }
            }
        }
    }
}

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

    #[test]
    fn combos_by_place() {
        let at = |s: &Vec<i32>, k: i32| s.iter().position(|x| *x == k);
        let mut s = vec![1, 2];
        let click = |s: &mut Vec<i32>, k: i32, shift: bool, ctrl: bool| Combo::of(shift, ctrl).click(s, at(s, k), k);
        click(&mut s, 3, true, false);
        assert_eq!(s, vec![1, 2, 3]);
        click(&mut s, 2, true, false);
        assert_eq!(s, vec![1, 3]);
        click(&mut s, 2, false, true);
        assert_eq!(s, vec![1, 3]);
        click(&mut s, 1, false, true);
        assert_eq!(s, vec![3]);
        click(&mut s, 3, true, true);
        click(&mut s, 4, true, true);
        assert_eq!(s, vec![3, 4]);
        click(&mut s, 9, false, false);
        assert_eq!(s, vec![9]);
        let same = |a: &i32, b: &i32| a == b;
        Combo::Toggle.linked(&mut s, vec![9, 5, 6], same);
        assert_eq!(s, vec![9, 5, 6]);
        Combo::Remove.linked(&mut s, vec![5, 9], same);
        assert_eq!(s, vec![6]);
        Combo::Replace.linked(&mut s, vec![1, 1, 2], same);
        assert_eq!(s, vec![1, 2]);
    }
}
