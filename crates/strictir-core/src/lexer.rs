//! Tokenizer, enforcing the physical syntax constraints (requirements ch. 2.1).
//!
//! Three rules live here rather than in the parser, because they are properties
//! of the byte stream rather than of the grammar: no newlines (REQ-SYN-001), no
//! comments (REQ-SYN-002), ASCII only (REQ-SYN-004).
//!
//! `#` is simpler than it used to be. The earlier design needed it for the `#T`
//! test marker, so the lexer had to admit exactly that one combination. Decision
//! tables make completeness structural, so `#T` is gone and `#` is now always an
//! error.

use crate::diag::{self, DiagResult, Diagnostic};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TokenKind {
    Ident,
    Number,
    /// `@db`, `@fn`, `@table`
    Directive,
    Punct,
    Eof,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Token {
    pub kind: TokenKind,
    pub text: String,
    pub offset: usize,
}

impl Token {
    pub fn is_punct(&self, value: &str) -> bool {
        self.kind == TokenKind::Punct && self.text == value
    }

    pub fn is_directive(&self, value: &str) -> bool {
        self.kind == TokenKind::Directive && self.text == value
    }
}

/// Longest match first, so `->` never lexes as `-` then `>`.
const PUNCTUATION: &[&str] = &[
    "->", "=>", "==", "!=", "<=", ">=", "&&", "||", "{", "}", "[", "]", "(", ")", ";", ",", ":",
    "!", "<", ">", ".", "*", "@",
];

/// Sequences that open a comment in languages this syntax borrows from.
/// REQ-SYN-002 defines no comment syntax, so meeting one is an error rather than
/// something to skip: silently discarding text would drop meaning the author
/// believed was recorded.
const COMMENT_OPENERS: &[&str] = &["//", "/*", "*/", "--", "#"];

const LINE_BREAKS: &[char] = &['\n', '\r', '\u{b}', '\u{c}'];

fn ident_start(c: char) -> bool {
    c.is_ascii_alphabetic() || c == '_'
}

fn ident_part(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_'
}

/// Reject newlines before any other processing, per REQ-SYN-001.
///
/// The requirement is explicit that the compiler does not run at all when a
/// newline is present, so this is a pre-pass rather than one lexer rule among
/// many. A source containing both a newline and a comment reports the newline.
///
/// Returns the text to tokenize, which differs from the input only when a single
/// trailing newline is explicitly tolerated.
pub fn check_physical_constraints(source: &str, allow_trailing_newline: bool) -> DiagResult<&str> {
    let mut text = source;
    if allow_trailing_newline {
        // A concession to POSIX tooling, never on by default.
        text = text.strip_suffix("\r\n").unwrap_or(text);
        if text.len() == source.len() {
            text = text.strip_suffix('\n').unwrap_or(text);
        }
    }

    if let Some((index, ch)) = text.char_indices().find(|(_, c)| LINE_BREAKS.contains(c)) {
        let named = match ch {
            '\n' => "\\n",
            '\r' => "\\r",
            '\u{b}' => "\\v",
            _ => "\\f",
        };
        return Err(Box::new(
            Diagnostic::new(
                diag::NEWLINE_NOT_ALLOWED,
                format!(
                    "Newline ({named}) at column {}. StrictIR source is a single-line \
                 stream with no line breaks.",
                    index + 1
                ),
            )
            .at(index)
            .detail("found", named),
        ));
    }
    Ok(text)
}

/// Turn source into tokens, or return the first diagnostic that stops it.
pub fn tokenize(source: &str, allow_trailing_newline: bool) -> DiagResult<Vec<Token>> {
    let text = check_physical_constraints(source, allow_trailing_newline)?;
    let bytes = text.as_bytes();
    let mut tokens = Vec::new();
    let mut i = 0usize;

    while i < bytes.len() {
        let ch = text[i..].chars().next().expect("index is a char boundary");

        if ch == ' ' || ch == '\t' {
            i += 1;
            continue;
        }

        if !ch.is_ascii() {
            return Err(Box::new(
                Diagnostic::new(
                    diag::NON_ASCII_CHARACTER,
                    format!(
                        "Non-ASCII character {ch:?} (U+{:04X}) at column {}. Identifiers \
                     and values must be ASCII.",
                        ch as u32,
                        i + 1
                    ),
                )
                .at(i)
                .detail("character", &ch.to_string())
                .detail("codepoint", &format!("U+{:04X}", ch as u32)),
            ));
        }

        if let Some(opener) = COMMENT_OPENERS.iter().find(|o| text[i..].starts_with(**o)) {
            return Err(Box::new(
                Diagnostic::new(
                    diag::COMMENT_NOT_ALLOWED,
                    format!(
                        "Comment opener {opener:?} at column {}. StrictIR defines no \
                     comment syntax.",
                        i + 1
                    ),
                )
                .at(i)
                .detail("opener", opener),
            ));
        }

        if ch == '@' {
            let start = i;
            i += 1;
            if i < bytes.len() && ident_start(bytes[i] as char) {
                while i < bytes.len() && ident_part(bytes[i] as char) {
                    i += 1;
                }
                tokens.push(Token {
                    kind: TokenKind::Directive,
                    text: text[start..i].to_string(),
                    offset: start,
                });
            } else {
                tokens.push(Token {
                    kind: TokenKind::Punct,
                    text: "@".to_string(),
                    offset: start,
                });
            }
            continue;
        }

        if ident_start(ch) {
            let start = i;
            while i < bytes.len() && ident_part(bytes[i] as char) {
                i += 1;
            }
            tokens.push(Token {
                kind: TokenKind::Ident,
                text: text[start..i].to_string(),
                offset: start,
            });
            continue;
        }

        if ch.is_ascii_digit() {
            let start = i;
            while i < bytes.len() && bytes[i].is_ascii_digit() {
                i += 1;
            }
            tokens.push(Token {
                kind: TokenKind::Number,
                text: text[start..i].to_string(),
                offset: start,
            });
            continue;
        }

        if let Some(punct) = PUNCTUATION.iter().find(|p| text[i..].starts_with(**p)) {
            tokens.push(Token {
                kind: TokenKind::Punct,
                text: (*punct).to_string(),
                offset: i,
            });
            i += punct.len();
            continue;
        }

        return Err(Box::new(
            Diagnostic::new(
                diag::INVALID_CHARACTER,
                format!(
                    "Character {ch:?} at column {} is not part of the StrictIR alphabet.",
                    i + 1
                ),
            )
            .at(i)
            .detail("character", &ch.to_string()),
        ));
    }

    tokens.push(Token {
        kind: TokenKind::Eof,
        text: String::new(),
        offset: bytes.len(),
    });
    Ok(tokens)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn code_of(source: &str) -> &'static str {
        tokenize(source, false).unwrap_err().code.name
    }

    #[test]
    fn any_line_break_is_rejected() {
        for source in [
            "@db User{id:ID!};\n",
            "@db User{\nid:ID!};",
            "@db User{id:ID!};\r\n",
            "@db User{id:ID!};\r",
            "@db User{id:ID!};\u{b}",
            "@db User{id:ID!};\u{c}",
        ] {
            assert_eq!(code_of(source), "NEWLINE_NOT_ALLOWED", "{source:?}");
        }
    }

    #[test]
    fn the_first_newline_position_is_reported() {
        let err = tokenize("@db A{x:ID!};\n@db B{y:ID!};", false).unwrap_err();
        assert_eq!(err.offset, Some(13));
    }

    #[test]
    fn newline_is_checked_before_other_errors() {
        // REQ-SYN-001 says the compiler does not run at all, so this is a
        // pre-pass rather than one lexer rule among many.
        assert_eq!(code_of("// comment\n@db A{x:ID!};"), "NEWLINE_NOT_ALLOWED");
    }

    #[test]
    fn a_single_trailing_newline_may_be_tolerated_explicitly() {
        let tokens = tokenize("@db A{x:ID!};\n", true).unwrap();
        assert_eq!(tokens.last().unwrap().kind, TokenKind::Eof);
    }

    #[test]
    fn tolerance_covers_only_one_trailing_break() {
        assert!(tokenize("@db A{x:ID!};\n\n", true).is_err());
    }

    #[test]
    fn comment_openers_are_rejected() {
        for source in [
            "@db A{x:ID!};// note",
            "@db A{x:ID!};/* note */",
            "@db A{x:ID!};-- note",
            "@db A{x:ID!};# note",
        ] {
            assert_eq!(code_of(source), "COMMENT_NOT_ALLOWED", "{source:?}");
        }
    }

    #[test]
    fn hash_is_now_always_an_error() {
        // Decision tables make completeness structural, so the `#T` marker that
        // once justified an exception here no longer exists.
        assert_eq!(code_of("#T[A=>B]"), "COMMENT_NOT_ALLOWED");
    }

    #[test]
    fn multibyte_characters_are_rejected() {
        assert_eq!(code_of("@db 利用者{id:ID!};"), "NON_ASCII_CHARACTER");
        let err = tokenize("@db 利用者{id:ID!};", false).unwrap_err();
        assert!(err
            .details
            .iter()
            .any(|(k, v)| k == "codepoint" && v.contains("U+5229")));
    }

    #[test]
    fn directives_and_identifiers() {
        let tokens = tokenize("@db User{id:ID!}", false).unwrap();
        assert_eq!(tokens[0].kind, TokenKind::Directive);
        assert_eq!(tokens[0].text, "@db");
        assert_eq!(tokens[1].kind, TokenKind::Ident);
        assert_eq!(tokens[1].text, "User");
    }

    #[test]
    fn punctuation_takes_the_longest_match() {
        let tokens = tokenize("a->b=>c==d!=e<=f>=g", false).unwrap();
        let puncts: Vec<&str> = tokens
            .iter()
            .filter(|t| t.kind == TokenKind::Punct)
            .map(|t| t.text.as_str())
            .collect();
        assert_eq!(puncts, ["->", "=>", "==", "!=", "<=", ">="]);
    }

    #[test]
    fn the_wildcard_lexes_as_punctuation() {
        let tokens = tokenize("[ADMIN,*]", false).unwrap();
        assert!(tokens.iter().any(|t| t.is_punct("*")));
    }

    #[test]
    fn offsets_are_byte_positions() {
        let tokens = tokenize("@db User", false).unwrap();
        assert_eq!(tokens[0].offset, 0);
        assert_eq!(tokens[1].offset, 4);
    }

    #[test]
    fn numbers_lex_separately_from_identifiers() {
        let tokens = tokenize("total>100", false).unwrap();
        assert_eq!(tokens[0].kind, TokenKind::Ident);
        assert_eq!(tokens[2].kind, TokenKind::Number);
        assert_eq!(tokens[2].text, "100");
    }
}
