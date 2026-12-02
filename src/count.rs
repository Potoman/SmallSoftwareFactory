//! Counting from 1 to 5 after the greeting (REQ-005).

use std::io::{self, Write};
use std::thread;
use std::time::Duration;

/// The last value counted.
pub const LAST: u32 = 5;

/// Time between two values.
pub const INTERVAL: Duration = Duration::from_secs(1);

/// Writes the values 1 to [`LAST`] to `out`, one per line, waiting `interval` before each
/// value. Each line is flushed as soon as it is written.
pub fn write_to<W: Write>(out: &mut W, interval: Duration) -> io::Result<()> {
    for value in 1..=LAST {
        thread::sleep(interval);
        writeln!(out, "{value}")?;
        out.flush()?;
    }
    Ok(())
}

/// Counts on standard output, one value per second.
pub fn print() -> io::Result<()> {
    write_to(&mut io::stdout().lock(), INTERVAL)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn req_005_write_to_writes_1_to_5_one_per_line() {
        let mut out = Vec::new();
        write_to(&mut out, Duration::ZERO).expect("write");
        assert_eq!(out, b"1\n2\n3\n4\n5\n");
    }
}
