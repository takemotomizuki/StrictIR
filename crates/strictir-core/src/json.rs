//! A reader for the one JSON shape a host sends: a flat object of field values.
//!
//! `{"u.role":"ADMIN","o.total":120,"o.paid":true}`
//!
//! Written by hand, like the writer in `diag.rs`. A runtime that drags a
//! serialization crate into every host embedding it is not independent, and the
//! shape accepted here is small enough to state completely: an object whose
//! values are strings, integers or booleans. Nesting, floats, arrays and `null`
//! are rejected with a message rather than coerced, because a silently mangled
//! axis value produces a confident wrong decision.

use crate::eval::{Bindings, Value};

/// Parse a flat JSON object into bindings.
pub fn parse_bindings(text: &str) -> Result<Bindings, String> {
    let mut reader = Reader {
        bytes: text.as_bytes(),
        pos: 0,
    };
    let bindings = reader.object()?;
    reader.skip_whitespace();
    if reader.pos != reader.bytes.len() {
        return Err(format!("trailing text at byte {}", reader.pos));
    }
    Ok(bindings)
}

struct Reader<'a> {
    bytes: &'a [u8],
    pos: usize,
}

impl Reader<'_> {
    fn skip_whitespace(&mut self) {
        while matches!(self.bytes.get(self.pos), Some(b' ' | b'\t' | b'\n' | b'\r')) {
            self.pos += 1;
        }
    }

    fn eat(&mut self, byte: u8) -> Result<(), String> {
        self.skip_whitespace();
        if self.bytes.get(self.pos) == Some(&byte) {
            self.pos += 1;
            return Ok(());
        }
        Err(format!("expected {:?} at byte {}", byte as char, self.pos))
    }

    fn object(&mut self) -> Result<Bindings, String> {
        let mut bindings = Bindings::new();
        self.eat(b'{')?;
        self.skip_whitespace();
        if self.bytes.get(self.pos) == Some(&b'}') {
            self.pos += 1;
            return Ok(bindings);
        }
        loop {
            let key = self.string()?;
            self.eat(b':')?;
            let value = self.value()?;
            bindings.set(&key, value);
            self.skip_whitespace();
            match self.bytes.get(self.pos) {
                Some(b',') => self.pos += 1,
                Some(b'}') => {
                    self.pos += 1;
                    return Ok(bindings);
                }
                _ => return Err(format!("expected ',' or '}}' at byte {}", self.pos)),
            }
        }
    }

    fn string(&mut self) -> Result<String, String> {
        self.eat(b'"')?;
        let mut out = String::new();
        loop {
            let Some(&byte) = self.bytes.get(self.pos) else {
                return Err("string is never closed".to_string());
            };
            self.pos += 1;
            match byte {
                b'"' => return Ok(out),
                b'\\' => {
                    let Some(&escape) = self.bytes.get(self.pos) else {
                        return Err("escape at end of input".to_string());
                    };
                    self.pos += 1;
                    match escape {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'n' => out.push('\n'),
                        b't' => out.push('\t'),
                        b'r' => out.push('\r'),
                        b'b' => out.push('\u{8}'),
                        b'f' => out.push('\u{c}'),
                        b'u' => {
                            let hex = self
                                .bytes
                                .get(self.pos..self.pos + 4)
                                .ok_or("truncated \\u escape")?;
                            let code = u32::from_str_radix(
                                std::str::from_utf8(hex).map_err(|_| "bad \\u escape")?,
                                16,
                            )
                            .map_err(|_| "bad \\u escape")?;
                            // Surrogate pairs would need a second escape; an
                            // identifier that needs one is not ASCII anyway.
                            out.push(char::from_u32(code).ok_or("bad \\u escape")?);
                            self.pos += 4;
                        }
                        other => return Err(format!("unknown escape \\{}", other as char)),
                    }
                }
                _ => {
                    // Multi-byte UTF-8 passes through one byte at a time.
                    let start = self.pos - 1;
                    let len = utf8_len(byte);
                    let piece = self
                        .bytes
                        .get(start..start + len)
                        .ok_or("truncated UTF-8 sequence")?;
                    out.push_str(std::str::from_utf8(piece).map_err(|_| "invalid UTF-8")?);
                    self.pos = start + len;
                }
            }
        }
    }

    fn value(&mut self) -> Result<Value, String> {
        self.skip_whitespace();
        match self.bytes.get(self.pos) {
            Some(b'"') => Ok(Value::Str(self.string()?)),
            Some(b't') => {
                self.literal("true")?;
                Ok(Value::Bool(true))
            }
            Some(b'f') => {
                self.literal("false")?;
                Ok(Value::Bool(false))
            }
            Some(b'-' | b'0'..=b'9') => self.number(),
            Some(byte) => Err(format!(
                "value at byte {} starts with {:?}; only strings, integers and \
                 booleans are accepted",
                self.pos, *byte as char
            )),
            None => Err("input ended where a value was expected".to_string()),
        }
    }

    fn literal(&mut self, word: &str) -> Result<(), String> {
        if self.bytes[self.pos..].starts_with(word.as_bytes()) {
            self.pos += word.len();
            return Ok(());
        }
        Err(format!("expected {word:?} at byte {}", self.pos))
    }

    fn number(&mut self) -> Result<Value, String> {
        let start = self.pos;
        if self.bytes.get(self.pos) == Some(&b'-') {
            self.pos += 1;
        }
        while matches!(self.bytes.get(self.pos), Some(b'0'..=b'9')) {
            self.pos += 1;
        }
        if matches!(self.bytes.get(self.pos), Some(b'.' | b'e' | b'E')) {
            return Err(format!(
                "the number at byte {start} is not an integer; axes compare \
                 integers, so a fraction would decide a case by rounding"
            ));
        }
        let text = std::str::from_utf8(&self.bytes[start..self.pos]).map_err(|_| "bad number")?;
        text.parse::<i64>()
            .map(Value::Int)
            .map_err(|_| format!("{text:?} does not fit in a 64-bit integer"))
    }
}

fn utf8_len(first: u8) -> usize {
    match first {
        0x00..=0x7F => 1,
        0xC0..=0xDF => 2,
        0xE0..=0xEF => 3,
        _ => 4,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn get(text: &str, path: &str) -> Option<Value> {
        parse_bindings(text).unwrap().get(path).cloned()
    }

    #[test]
    fn a_flat_object_becomes_bindings() {
        let text = r#"{"u.role":"ADMIN","o.total":120,"o.paid":true,"o.limit":-3}"#;
        assert_eq!(get(text, "u.role"), Some(Value::Str("ADMIN".into())));
        assert_eq!(get(text, "o.total"), Some(Value::Int(120)));
        assert_eq!(get(text, "o.paid"), Some(Value::Bool(true)));
        assert_eq!(get(text, "o.limit"), Some(Value::Int(-3)));
    }

    #[test]
    fn whitespace_and_an_empty_object_are_fine() {
        assert!(parse_bindings("  { }  ").unwrap().paths().next().is_none());
        let text = " {\n  \"u.a\" : \"X\" ,\n  \"u.b\" : false\n} ";
        assert_eq!(get(text, "u.b"), Some(Value::Bool(false)));
    }

    #[test]
    fn escapes_in_keys_and_values_are_read() {
        let text = r#"{"u.name":"a\"b\\cA"}"#;
        assert_eq!(get(text, "u.name"), Some(Value::Str("a\"b\\cA".into())));
    }

    #[test]
    fn shapes_that_would_have_to_be_guessed_at_are_refused() {
        // Each of these could be coerced into something. Coercing an axis value
        // produces a confident wrong decision, which is worse than an error.
        for text in [
            r#"{"a":1.5}"#,
            r#"{"a":null}"#,
            r#"{"a":[1]}"#,
            r#"{"a":{"b":1}}"#,
            r#"{"a":1}}"#,
            r#"{"a" 1}"#,
            r#"{"a":1,}"#,
            "[1]",
            "",
        ] {
            assert!(parse_bindings(text).is_err(), "{text:?} should be refused");
        }
    }

    #[test]
    fn a_later_key_wins_over_an_earlier_one() {
        assert_eq!(get(r#"{"a":1,"a":2}"#, "a"), Some(Value::Int(2)));
    }
}
