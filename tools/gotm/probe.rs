//! Replay the host observations supported by the save summary on the linked CIVVIS revision.
use civvis::{
    game::Action,
    hex::offset_to_axial,
    mirror::{host_production_key, LiveMirror, Snapshot, StateSnapshot, TilesChunk},
    name::Name,
};
use serde_json::{json, Value};
use std::io;

fn mirror(tiles: &Value, seat: &Value, cities: &Value) -> LiveMirror {
    with_units(tiles, seat, cities, &[])
}

fn with_units(tiles: &Value, seat: &Value, cities: &Value, units: &[Value]) -> LiveMirror {
    let chunk: TilesChunk = serde_json::from_value(tiles.clone()).unwrap();
    let mut snapshot = Snapshot::default();
    snapshot.merge_sweep(&chunk);
    let state: StateSnapshot = serde_json::from_value(json!({
        "turn":chunk.turn, "seat":seat, "cities":cities,"units":units
    }))
    .unwrap();
    LiveMirror::new(&snapshot, &state, state.seat.players, 1, 500, 0)
}

fn main() {
    let input: Value = serde_json::from_reader(io::stdin()).unwrap();
    let seat = &input["seat"];
    let cities = input["cities"].as_array().unwrap();
    // Supply the Settlers through the same public snapshot interface on
    // revisions where direct unit creation is internal to the library.
    let settlers: Vec<_> = cities
        .iter()
        .filter(|c| c["founded"].is_number())
        .map(|c| {
            json!({"id":c["id"], "kind":"UNIT_SETTLER", "x":c["x"], "y":c["y"],
                        "hp":100, "moves":2, "max_moves":2})
        })
        .collect();
    let opening = with_units(&input["start"], seat, &json!([]), &settlers);
    let mut game = opening.game;
    let pos = |v: &Value| {
        offset_to_axial(
            v["x"].as_i64().unwrap() as i32,
            v["y"].as_i64().unwrap() as i32,
        )
    };
    let mut found = Vec::new();
    // Replay in chronological order. Re-anchor after a refusal so it cannot
    // erase a real city and make the next candidate artificially legal.
    for city in cities {
        let at = pos(city);
        game.turn = city["appeared"].as_u64().unwrap() as u32;
        if city["founded"].is_number() {
            let unit = opening.uid_of[&city["id"].as_i64().unwrap()];
            let result = game.apply(0, &Action::FoundCity { unit });
            let present = game.city_at(at).is_some();
            found.push(
                json!({"turn":game.turn,"plot":city["plot"],"error":result.err(),
                "present":present, "range_blocked":!present && game.within_city_range(at)}),
            );
        }
        if game.city_at(at).is_none() {
            game.place_city(0, at, None);
        }
    }

    // Rebuild with district plots reserved for their recorded owners, but
    // without any districts standing. Probe the site gate in isolation.
    let mut stripped = input["cities"].clone();
    for city in stripped.as_array_mut().unwrap() {
        city["wonders"] = json!([]);
        city["districts"] = json!([]);
        city["buildings"] = json!([]);
    }
    let sites = mirror(&input["end"], seat, &stripped);
    let mut placements = Vec::new();
    let mut missing = Vec::new();
    for city in cities {
        let cid = sites.cid_of[&city["id"].as_i64().unwrap()];
        for district in city["districts"].as_array().unwrap() {
            let native = district["type"].as_str().unwrap();
            let Some(key) = host_production_key(&sites.game.rules, native, None) else {
                missing.push(native);
                continue;
            };
            let Some(name) = key.strip_prefix("district:") else {
                missing.push(native);
                continue;
            };
            let at = pos(district);
            let owned = sites.game.cities[&cid].owned_tiles.contains(&at);
            let legal = sites
                .game
                .district_sites(cid, Name::new(name))
                .contains(&at);
            placements.push(
                json!({"plot": district["plot"], "type":native, "owned":owned,
                                    "legal":legal,"complete":district["complete"]}),
            );
        }
    }
    for native in input["items"].as_array().unwrap() {
        let tag = native.as_str().unwrap();
        if host_production_key(&sites.game.rules, tag, None).is_none() {
            missing.push(tag);
        }
    }

    // Replay score changes that do not depend on identifying a new district.
    // score_parts bypasses the live host's observed-score override. The rules
    // use cardinalities, so use distinct labels for unnamed tree completions.
    let mut score = mirror(&input["start"], seat, &json!([])).game;
    let mut ids = Vec::new();
    let mut timeline = Vec::new();
    for row in input["turns"].as_array().unwrap() {
        let count = |s: &str| row[s].as_u64().unwrap() as usize;
        score.turn = count("turn") as u32;
        while ids.len() < count("cities") {
            ids.push(score.place_city(0, pos(&cities[ids.len()]), None));
        }
        let mut score = score.clone();
        let player = &mut score.players[0];
        player.era_score = row["era"].as_i64().unwrap();
        player.great_people.resize(count("people"), String::new());
        for (tree, size) in [
            (&mut player.techs, count("techs")),
            (&mut player.civics, count("civics")),
        ] {
            tree.clear();
            for i in 0..size {
                tree.insert(Name::new(&format!("node_{i}")));
            }
        }
        for (i, &cid) in ids.iter().enumerate() {
            let city = score.cities.get_mut(&cid).unwrap();
            city.pop = row["population"][i].as_i64().unwrap() as i32;
        }
        if let Some(cid) = ids.first() {
            let city = score.cities.get_mut(cid).unwrap();
            city.buildings
                .resize(count("buildings"), Name::new("monument"));
            for i in city.wonders.len()..count("wonders") {
                city.wonders
                    .insert(Name::new(&format!("wonder_{i}")), city.pos);
            }
        }
        let parts = score.score_parts(0);
        timeline.push(json!({"turn":score.turn, "parts":parts, "model":parts.iter().sum::<i64>()}));
    }
    let mut bare = input["cities"].clone();
    for city in bare.as_array_mut().unwrap() {
        city["wonders"] = json!([]);
    }
    let mut works = mirror(&input["end"], seat, &bare);
    let mut wonders = Vec::new();
    // Isolate the tile test. Supply all unlocks and a religion so missing
    // policy/research history cannot exclude an otherwise valid wonder.
    works.game.players[0].religion = Some("probe".to_string());
    for tech in works.game.rules.techs.keys() {
        works.game.players[0].techs.insert(*tech);
    }
    for civic in works.game.rules.civics.keys() {
        works.game.players[0].civics.insert(*civic);
    }
    for city in cities {
        let cid = works.cid_of[&city["id"].as_i64().unwrap()];
        for wonder in city["wonders"].as_array().unwrap() {
            let native = wonder["type"].as_str().unwrap();
            if let Some(key) = host_production_key(&works.game.rules, native, None) {
                let Some(name) = key.strip_prefix("wonder:") else {
                    missing.push(native);
                    continue;
                };
                let at = pos(wonder);
                let legal = works.game.wonder_sites(cid, name).contains(&at);
                wonders.push(json!({"plot":wonder["plot"], "type":native, "legal":legal,
                    "owned": works.game.cities[&cid].owned_tiles.contains(&at)}));
            } else {
                missing.push(native);
            }
        }
    }
    // A second mirror removes only Biosphere. Leave the host Appeal
    // values out of both boards, including the one used as a control.
    let mut control = input["cities"].clone();
    for city in control.as_array_mut().unwrap() {
        city["wonders"]
            .as_array_mut()
            .unwrap()
            .retain(|w| w["type"] != "BUILDING_BIOSPHERE");
    }
    let appeals = |board: &LiveMirror| -> Vec<_> {
        input["end"]["plots"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| board.game.tile_appeal(pos(p)))
            .collect()
    };
    let without = if control != input["cities"] {
        appeals(&mirror(&input["end"], seat, &control))
    } else {
        Vec::new()
    };
    let mut final_board = mirror(&input["end"], seat, &input["cities"]);
    let appeal = appeals(&final_board);
    // The summary does not identify completed civics. Treat Conservation
    // as a sensitivity test, never as evidence it was actually researched.
    final_board.game.players[0]
        .civics
        .insert(Name::new("conservation"));
    let conservation = appeals(&final_board);
    println!(
        "{}",
        json!({"found":found,"placements":placements,"unmapped":missing,
        "appeal":appeal, "without_biosphere":without, "wonders":wonders, "conservation":conservation,"timeline":timeline})
    );
}
