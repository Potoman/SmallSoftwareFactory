//! SoftwareFactory: a program that greets (REQ-004), counts from 1 to 5 (REQ-005), then
//! exits (REQ-003).
//!
//! Exit codes:
//! - `0`: the work is done;
//! - `1`: the output cannot be written to standard output, with a message on stderr;
//! - `2`: invalid command line (unknown option or unexpected argument), with a message on stderr;
//! - `130` / `143`: interrupted by `SIGINT` / `SIGTERM` before the work was done.

mod cli;
mod count;
mod greeting;
mod signals;

use std::process::ExitCode;

/// Exit code when the output cannot be written to standard output.
const EXIT_OUTPUT: u8 = 1;

/// Exit code for a command line the program does not accept.
const EXIT_USAGE: u8 = 2;

fn main() -> ExitCode {
    // Installed first, so that an early SIGINT/SIGTERM stops the program with 130/143.
    signals::install();

    // The greeting comes first, whatever the command line.
    let code = if let Err(err) = greeting::print() {
        eprintln!("error: cannot write the greeting to standard output: {err}");
        ExitCode::from(EXIT_OUTPUT)
    } else {
        match cli::parse(std::env::args_os().skip(1)) {
            Ok(()) => match count::print() {
                Ok(()) => ExitCode::SUCCESS,
                Err(err) => {
                    eprintln!("error: cannot write to standard output: {err}");
                    ExitCode::from(EXIT_OUTPUT)
                }
            },
            Err(err) => {
                eprintln!("error: {err}");
                ExitCode::from(EXIT_USAGE)
            }
        }
    };

    // The exit code is decided: a signal received from now on does not change it.
    signals::mark_done();
    code
}
