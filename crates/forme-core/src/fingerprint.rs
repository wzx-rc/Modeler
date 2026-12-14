//! A value's fingerprint: everything serde would write, fed straight into a
//! hasher (numbers by their bits), with no text made on the way. The app
//! asks one of each SDF object's scene every frame to know whether its
//! mesh, bricks or program are still its own: as JSON that took 2 ms for
//! 1 600 shapes, a lot of it formatting floats.

use serde::ser::{self, Serialize};
use std::hash::Hasher;

/// The value's fingerprint (the same value always gives the same one).
pub fn fingerprint<T: Serialize + ?Sized>(v: &T) -> u64 {
    let mut h = Fnv(0xcbf2_9ce4_8422_2325);
    let _ = v.serialize(&mut Feed(&mut h));
    h.finish()
}

/// Feeds the value into a hasher of the caller's.
pub fn hash_into<T: Serialize + ?Sized, H: Hasher>(v: &T, h: &mut H) {
    let _ = v.serialize(&mut Feed(h));
}

/// FNV-1a over 64-bit words: fast, and enough to tell scenes apart.
struct Fnv(u64);

impl Hasher for Fnv {
    fn finish(&self) -> u64 {
        // a last mix so nearby inputs spread
        let mut x = self.0;
        x ^= x >> 33;
        x = x.wrapping_mul(0xff51_afd7_ed55_8ccd);
        x ^= x >> 33;
        x
    }
    fn write(&mut self, bytes: &[u8]) {
        for b in bytes {
            self.0 = (self.0 ^ *b as u64).wrapping_mul(0x0000_0100_0000_01b3);
        }
    }
    fn write_u64(&mut self, v: u64) {
        self.0 = (self.0 ^ v).wrapping_mul(0x0000_0100_0000_01b3);
        self.0 ^= self.0 >> 29;
    }
    fn write_u32(&mut self, v: u32) {
        self.write_u64(v as u64);
    }
    fn write_u8(&mut self, v: u8) {
        self.write_u64(v as u64);
    }
    fn write_usize(&mut self, v: usize) {
        self.write_u64(v as u64);
    }
}

struct Feed<'a, H: Hasher>(&'a mut H);

#[derive(Debug)]
struct Never;

impl std::fmt::Display for Never {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("fingerprint")
    }
}

impl std::error::Error for Never {}

impl ser::Error for Never {
    fn custom<T: std::fmt::Display>(_: T) -> Self {
        Never
    }
}

// a tag before each kind of value, so a sequence's end or an absent value
// cannot read as the next one's start
const T_BOOL: u64 = 1;
const T_INT: u64 = 2;
const T_FLOAT: u64 = 3;
const T_STR: u64 = 4;
const T_NONE: u64 = 5;
const T_SOME: u64 = 6;
const T_UNIT: u64 = 7;
const T_VARIANT: u64 = 8;
const T_SEQ: u64 = 9;
const T_MAP: u64 = 10;
const T_END: u64 = 11;
const T_BYTES: u64 = 12;

impl<'a, 'b, H: Hasher> ser::Serializer for &'b mut Feed<'a, H> {
    type Ok = ();
    type Error = Never;
    type SerializeSeq = Self;
    type SerializeTuple = Self;
    type SerializeTupleStruct = Self;
    type SerializeTupleVariant = Self;
    type SerializeMap = Self;
    type SerializeStruct = Self;
    type SerializeStructVariant = Self;

    fn serialize_bool(self, v: bool) -> Result<(), Never> {
        self.0.write_u64(T_BOOL << 32 | v as u64);
        Ok(())
    }
    fn serialize_i8(self, v: i8) -> Result<(), Never> {
        self.serialize_i64(v as i64)
    }
    fn serialize_i16(self, v: i16) -> Result<(), Never> {
        self.serialize_i64(v as i64)
    }
    fn serialize_i32(self, v: i32) -> Result<(), Never> {
        self.serialize_i64(v as i64)
    }
    fn serialize_i64(self, v: i64) -> Result<(), Never> {
        self.0.write_u64(T_INT);
        self.0.write_u64(v as u64);
        Ok(())
    }
    fn serialize_u8(self, v: u8) -> Result<(), Never> {
        self.serialize_u64(v as u64)
    }
    fn serialize_u16(self, v: u16) -> Result<(), Never> {
        self.serialize_u64(v as u64)
    }
    fn serialize_u32(self, v: u32) -> Result<(), Never> {
        self.serialize_u64(v as u64)
    }
    fn serialize_u64(self, v: u64) -> Result<(), Never> {
        self.0.write_u64(T_INT);
        self.0.write_u64(v);
        Ok(())
    }
    fn serialize_f32(self, v: f32) -> Result<(), Never> {
        self.0.write_u64(T_FLOAT << 32 | v.to_bits() as u64);
        Ok(())
    }
    fn serialize_f64(self, v: f64) -> Result<(), Never> {
        self.0.write_u64(T_FLOAT);
        self.0.write_u64(v.to_bits());
        Ok(())
    }
    fn serialize_char(self, v: char) -> Result<(), Never> {
        self.serialize_u64(v as u64)
    }
    fn serialize_str(self, v: &str) -> Result<(), Never> {
        self.0.write_u64(T_STR << 32 | v.len() as u64);
        self.0.write(v.as_bytes());
        Ok(())
    }
    fn serialize_bytes(self, v: &[u8]) -> Result<(), Never> {
        self.0.write_u64(T_BYTES << 32 | v.len() as u64);
        self.0.write(v);
        Ok(())
    }
    fn serialize_none(self) -> Result<(), Never> {
        self.0.write_u64(T_NONE);
        Ok(())
    }
    fn serialize_some<T: Serialize + ?Sized>(self, v: &T) -> Result<(), Never> {
        self.0.write_u64(T_SOME);
        v.serialize(self)
    }
    fn serialize_unit(self) -> Result<(), Never> {
        self.0.write_u64(T_UNIT);
        Ok(())
    }
    fn serialize_unit_struct(self, _: &'static str) -> Result<(), Never> {
        self.serialize_unit()
    }
    fn serialize_unit_variant(self, _: &'static str, i: u32, _: &'static str) -> Result<(), Never> {
        self.0.write_u64(T_VARIANT << 32 | i as u64);
        Ok(())
    }
    fn serialize_newtype_struct<T: Serialize + ?Sized>(self, _: &'static str, v: &T) -> Result<(), Never> {
        v.serialize(self)
    }
    fn serialize_newtype_variant<T: Serialize + ?Sized>(self, _: &'static str, i: u32, _: &'static str, v: &T) -> Result<(), Never> {
        self.0.write_u64(T_VARIANT << 32 | i as u64);
        v.serialize(self)
    }
    fn serialize_seq(self, len: Option<usize>) -> Result<Self, Never> {
        self.0.write_u64(T_SEQ << 32 | len.unwrap_or(u32::MAX as usize) as u64);
        Ok(self)
    }
    fn serialize_tuple(self, len: usize) -> Result<Self, Never> {
        self.serialize_seq(Some(len))
    }
    fn serialize_tuple_struct(self, _: &'static str, len: usize) -> Result<Self, Never> {
        self.serialize_seq(Some(len))
    }
    fn serialize_tuple_variant(self, _: &'static str, i: u32, _: &'static str, len: usize) -> Result<Self, Never> {
        self.0.write_u64(T_VARIANT << 32 | i as u64);
        self.serialize_seq(Some(len))
    }
    fn serialize_map(self, len: Option<usize>) -> Result<Self, Never> {
        self.0.write_u64(T_MAP << 32 | len.unwrap_or(u32::MAX as usize) as u64);
        Ok(self)
    }
    fn serialize_struct(self, _: &'static str, len: usize) -> Result<Self, Never> {
        self.serialize_map(Some(len))
    }
    fn serialize_struct_variant(self, _: &'static str, i: u32, _: &'static str, len: usize) -> Result<Self, Never> {
        self.0.write_u64(T_VARIANT << 32 | i as u64);
        self.serialize_map(Some(len))
    }
}

impl<'a, 'b, H: Hasher> Feed<'a, H> {
    fn end(&mut self) -> Result<(), Never> {
        self.0.write_u64(T_END);
        Ok(())
    }
}

macro_rules! compound {
    ($tr:ident, $f:ident $(, $name:ident)?) => {
        impl<'a, 'b, H: Hasher> ser::$tr for &'b mut Feed<'a, H> {
            type Ok = ();
            type Error = Never;
            fn $f<T: Serialize + ?Sized>(&mut self, $($name: &'static str,)? v: &T) -> Result<(), Never> {
                $(let _ = $name;)?
                v.serialize(&mut **self)
            }
            fn end(self) -> Result<(), Never> {
                Feed::end(self)
            }
        }
    };
}

compound!(SerializeSeq, serialize_element);
compound!(SerializeTuple, serialize_element);
compound!(SerializeTupleStruct, serialize_field);
compound!(SerializeTupleVariant, serialize_field);

impl<'a, 'b, H: Hasher> ser::SerializeMap for &'b mut Feed<'a, H> {
    type Ok = ();
    type Error = Never;
    fn serialize_key<T: Serialize + ?Sized>(&mut self, k: &T) -> Result<(), Never> {
        k.serialize(&mut **self)
    }
    fn serialize_value<T: Serialize + ?Sized>(&mut self, v: &T) -> Result<(), Never> {
        v.serialize(&mut **self)
    }
    fn end(self) -> Result<(), Never> {
        Feed::end(self)
    }
}

impl<'a, 'b, H: Hasher> ser::SerializeStruct for &'b mut Feed<'a, H> {
    type Ok = ();
    type Error = Never;
    fn serialize_field<T: Serialize + ?Sized>(&mut self, _: &'static str, v: &T) -> Result<(), Never> {
        // fields come in their declared order: their names add nothing
        v.serialize(&mut **self)
    }
    fn skip_field(&mut self, _: &'static str) -> Result<(), Never> {
        self.0.write_u64(T_NONE);
        Ok(())
    }
    fn end(self) -> Result<(), Never> {
        Feed::end(self)
    }
}

impl<'a, 'b, H: Hasher> ser::SerializeStructVariant for &'b mut Feed<'a, H> {
    type Ok = ();
    type Error = Never;
    fn serialize_field<T: Serialize + ?Sized>(&mut self, _: &'static str, v: &T) -> Result<(), Never> {
        v.serialize(&mut **self)
    }
    fn end(self) -> Result<(), Never> {
        Feed::end(self)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::demo;

    #[test]
    fn scenes_told_apart_and_the_same_kept() {
        let a = demo::tank(200);
        let b = a.clone();
        assert_eq!(fingerprint(&a), fingerprint(&b));
        // one shape moved by a hair
        let mut c = a.clone();
        let id = *c.nodes.keys().nth(40).unwrap();
        c.node_mut(id).unwrap().transform.pos.x += 1e-4;
        assert_ne!(fingerprint(&a), fingerprint(&c));
        // a shape turned off, a name changed
        let mut d = a.clone();
        d.node_mut(id).unwrap().visible = false;
        assert_ne!(fingerprint(&a), fingerprint(&d));
        let mut e = a.clone();
        e.node_mut(id).unwrap().name.push('x');
        assert_ne!(fingerprint(&a), fingerprint(&e));
        // None and Some(0) differ, as do [1, 2], [] and [1], [2]
        assert_ne!(fingerprint(&None::<u32>), fingerprint(&Some(0u32)));
        assert_ne!(fingerprint(&(vec![1u32, 2], Vec::<u32>::new())), fingerprint(&(vec![1u32], vec![2u32])));
    }
}
