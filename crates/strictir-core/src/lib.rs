//! StrictIR: a decision-table language for AI-assisted development.
//!
//! A rule is written once, as a sparse decision table, and executed directly.
//! There is no generated implementation, so there is nothing that can drift from
//! the specification.
//!
//! The design is measured rather than argued; see `docs/TOKENS.md`. Two findings
//! shape it. Writing the decision once instead of three times (table, branches,
//! tests) is what makes the notation cheaper than plain code plus tests -- at
//! 8x8 axes, 0.09x. And the language's own surface area is a fixed cost every
//! user pays, because a model must read a reference document to write it, so
//! the core is kept small enough to teach in a few hundred tokens.

pub mod ast;
pub mod check;
pub mod diag;
pub mod emit;
pub mod eval;
pub mod json;
pub mod lexer;
pub mod parser;
pub mod reference;

pub use ast::Program;
pub use check::check;
pub use diag::{Diagnostic, Severity};
pub use emit::{prettify, render};
pub use eval::{evaluate, Bindings, Value};
pub use parser::parse;
