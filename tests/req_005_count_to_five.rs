//! REQ-005: after the greeting, the program counts from 1 to 5, one value per second.
//!
//! Every test gives up with a failure (and kills the program) instead of hanging when the
//! program does not stop in time.

use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, ExitStatus, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const APP: &str = env!("CARGO_BIN_EXE_software-factory");

const GREETING: &str = "Hello World !";

/// Time the program has to count and stop by itself.
const RUN_LIMIT: Duration = Duration::from_secs(30);

/// Time the program has to stop after a signal or a rejected command line.
const STOP_LIMIT: Duration = Duration::from_secs(5);

fn wait_or_fail(child: &mut Child, limit: Duration, what: &str) -> ExitStatus {
    let start = Instant::now();
    loop {
        if let Some(status) = child.try_wait().expect("try_wait failed") {
            return status;
        }
        if start.elapsed() >= limit {
            let _ = child.kill();
            let _ = child.wait();
            panic!("{what}: still running after {limit:?}, killed");
        }
        thread::sleep(Duration::from_millis(10));
    }
}

/// Exit code as a shell reports it: the code itself, or 128 + signal number.
fn shell_code(status: ExitStatus) -> i32 {
    use std::os::unix::process::ExitStatusExt;
    match (status.code(), status.signal()) {
        (Some(code), _) => code,
        (None, Some(sig)) => 128 + sig,
        (None, None) => panic!("unexpected exit status {status:?}"),
    }
}

fn lines(out: &[u8]) -> Vec<String> {
    String::from_utf8_lossy(out).lines().map(str::to_owned).collect()
}

/// A fresh, empty directory for the files of one test.
fn scratch_dir(name: &str) -> PathBuf {
    let dir = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join(name);
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).expect("create scratch dir");
    dir
}

/// Starts the program with `args`, stdin from `/dev/null` and stdout to `out.txt` in a
/// fresh directory. Returns the child and the path of `out.txt`.
fn spawn_to_file(test: &str, args: &[&str]) -> (Child, PathBuf) {
    let out_path = scratch_dir(test).join("out.txt");
    let child = Command::new(APP)
        .args(args)
        .stdin(Stdio::null())
        .stdout(File::create(&out_path).expect("create out.txt"))
        .stderr(Stdio::null())
        .spawn()
        .expect("cannot start the program");
    (child, out_path)
}

extern "C" {
    fn kill(pid: i32, sig: i32) -> i32;
}

const SIGINT: i32 = 2;

#[test]
fn req_005_step1_greeting_then_1_to_5_and_exit_0() {
    let (mut child, out_path) = spawn_to_file("req_005_step1", &[]);
    let status = wait_or_fail(&mut child, RUN_LIMIT, "normal run");
    let out = std::fs::read(&out_path).expect("read out.txt");
    assert_eq!(shell_code(status), 0);
    assert_eq!(lines(&out), [GREETING, "1", "2", "3", "4", "5"]);
}

#[test]
fn req_005_step2_one_value_per_second() {
    let mut child = Command::new(APP)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .spawn()
        .expect("cannot start the program");
    let stdout = child.stdout.take().expect("stdout");
    let reader = thread::spawn(move || {
        BufReader::new(stdout)
            .lines()
            .map(|line| (Instant::now(), line.expect("read line")))
            .collect::<Vec<_>>()
    });
    let status = wait_or_fail(&mut child, RUN_LIMIT, "normal run");
    let timed = reader.join().expect("stdout reader");
    assert_eq!(shell_code(status), 0);
    let texts: Vec<&str> = timed.iter().map(|(_, line)| line.as_str()).collect();
    assert_eq!(texts, [GREETING, "1", "2", "3", "4", "5"]);
    for pair in timed.windows(2) {
        let gap = pair[1].0.duration_since(pair[0].0);
        assert!(
            gap >= Duration::from_millis(500) && gap <= Duration::from_millis(1500),
            "{:?} printed {gap:?} after {:?}",
            pair[1].1,
            pair[0].1
        );
    }
}

#[test]
fn req_005_step3_sigint_while_counting_stops_without_remaining_values() {
    let (mut child, out_path) = spawn_to_file("req_005_step3", &[]);
    thread::sleep(Duration::from_millis(2500));
    // SAFETY: plain system call on the pid of a child we have not reaped yet.
    let rc = unsafe { kill(child.id() as i32, SIGINT) };
    assert_eq!(rc, 0, "kill failed");
    let status = wait_or_fail(&mut child, STOP_LIMIT, "after SIGINT");
    let out = std::fs::read_to_string(&out_path).expect("read out.txt");
    assert_eq!(shell_code(status), 130);
    assert_eq!(out.lines().next(), Some(GREETING));
    assert!(!out.contains('5'), "out.txt: {out:?}");
}

#[test]
fn req_005_step4_rejected_command_line_does_not_count() {
    let (mut child, out_path) = spawn_to_file("req_005_step4", &["--req-005-unknown-option"]);
    let status = wait_or_fail(&mut child, STOP_LIMIT, "unknown option");
    let out = std::fs::read(&out_path).expect("read out.txt");
    assert_ne!(shell_code(status), 0);
    assert_eq!(lines(&out), [GREETING]);
}
