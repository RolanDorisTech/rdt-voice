use std::{env, fs, path::PathBuf};

fn is_valid_build_timestamp(value: &str) -> bool {
    let bytes = value.as_bytes();
    bytes.len() == 20
        && bytes[4] == b'-'
        && bytes[7] == b'-'
        && bytes[10] == b'T'
        && bytes[13] == b':'
        && bytes[16] == b':'
        && bytes[19] == b'Z'
        && bytes[0..4].iter().all(|byte| byte.is_ascii_digit())
        && bytes[5..7].iter().all(|byte| byte.is_ascii_digit())
        && bytes[8..10].iter().all(|byte| byte.is_ascii_digit())
        && bytes[11..13].iter().all(|byte| byte.is_ascii_digit())
        && bytes[14..16].iter().all(|byte| byte.is_ascii_digit())
        && bytes[17..19].iter().all(|byte| byte.is_ascii_digit())
}

fn main() {
    println!("cargo:rerun-if-env-changed=RDT_BUILD_ID");
    println!("cargo:rerun-if-env-changed=RDT_BUILD_TIMESTAMP");

    let build_id = match env::var("RDT_BUILD_ID") {
        Ok(value) if is_valid_build_id(value.trim()) => value.trim().to_string(),
        Ok(value) if !value.trim().is_empty() && value.trim() != "dev-unmarked" => {
            panic!(
                "Invalid RDT_BUILD_ID '{value}'. Expected four characters: platform digit, uppercase letter, two digits (for example, 1A10)."
            );
        }
        _ => source_build_id(),
    };
    println!("cargo:rustc-env=RDT_BUILD_ID={build_id}");
    let build_timestamp = match env::var("RDT_BUILD_TIMESTAMP") {
        Ok(value) if is_valid_build_timestamp(value.trim()) => value.trim().to_string(),
        Ok(value) if !value.trim().is_empty() && value.trim() != "not-available" => {
            panic!("Invalid RDT_BUILD_TIMESTAMP: {value:?}");
        }
        _ => "not-available".to_string(),
    };
    println!("cargo:rustc-env=RDT_BUILD_TIMESTAMP={build_timestamp}");
    tauri_build::build();
}

fn is_valid_build_id(value: &str) -> bool {
    let bytes = value.as_bytes();
    bytes.len() == 4
        && matches!(bytes[0], b'0'..=b'5')
        && bytes[1].is_ascii_uppercase()
        && bytes[2].is_ascii_digit()
        && bytes[3].is_ascii_digit()
}

fn source_build_id() -> String {
    let manifest_dir = PathBuf::from(
        env::var_os("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR is set by Cargo"),
    );
    let project_root = manifest_dir
        .parent()
        .expect("Tauri manifest directory is inside rdt_connect");
    let marker_file = project_root.join("scripts").join("build-id-sequence.txt");
    println!("cargo:rerun-if-changed={}", marker_file.display());

    let stored = fs::read_to_string(&marker_file).unwrap_or_else(|error| {
        panic!(
            "Could not read active RDT Connect build marker {}: {error}",
            marker_file.display()
        )
    });
    let marker = stored.trim();
    if !is_valid_build_id(marker) {
        panic!(
            "Invalid active RDT Connect build marker '{marker}'. Expected four characters: platform digit, uppercase letter, two digits (for example, 1A10)."
        );
    }
    marker.to_string()
}
