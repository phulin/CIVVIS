//! Inspect the CIVVIS mirror after a full sweep, separately from prediction.
use civvis::{
    hex::offset_to_axial,
    mirror::{host_production_key, LiveMirror, Snapshot, StateSnapshot, TilesChunk},
};
use serde_json::{json, Value};
use std::{collections::BTreeMap, io};

fn main() {
    let input: Value = serde_json::from_reader(io::stdin()).unwrap();
    if input.is_object() {
        println!("{}", found_after_loss(&input));
        return;
    }
    let mut out = Vec::new();
    for board in input.as_array().unwrap() {
        let tiles: TilesChunk = serde_json::from_value(board["board"].clone()).unwrap();
        let mut snap = Snapshot::default();
        snap.merge_sweep(&tiles);
        let state: StateSnapshot = serde_json::from_value(board["state"].clone()).unwrap();
        let mirror = LiveMirror::new(&snap, &state, state.seat.players, 1, 500, 0);
        let g = &mirror.game;
        let p = &g.players[0];
        let host_ids: BTreeMap<_, _> = mirror.cid_of.iter().map(|(&k, &v)| (v, k)).collect();
        let cities: Vec<_> = mirror
            .cid_of
            .iter()
            .map(|(id, cid)| {
                let c = &g.cities[cid];
                let pos = civvis::hex::axial_to_offset(c.pos.0, c.pos.1);
                json!({"id":id,"x":pos.0,"y":pos.1,"population":c.pop,
                "buildings":c.buildings.iter().map(|n|n.to_string()).collect::<Vec<_>>()})
            })
            .collect();
        let mut keys = BTreeMap::new();
        for tag in board["labels"].as_array().unwrap() {
            let name = tag.as_str().unwrap();
            keys.insert(name, host_production_key(&g.rules, name, None));
        }
        let plots: Vec<_> = tiles
            .plots
            .iter()
            .map(|plot| {
                let pos = offset_to_axial(plot.x, plot.y);
                let Some(t) = g.map.get(pos) else {
                    return Value::Null;
                };
                let river = t
                    .river_edges
                    .iter()
                    .enumerate()
                    .fold(0u8, |bits, (i, &wet)| bits | ((wet as u8) << i));
                json!([
                    t.terrain.to_string(),
                    t.hills,
                    t.feature.map(|n| n.to_string()),
                    t.resource.map(|n| n.to_string()),
                    t.improvement.map(|n| n.to_string()),
                    t.pillaged,
                    river,
                    t.has_river(),
                    t.owner_city.and_then(|cid| host_ids.get(&cid)),
                    t.district.map(|n| n.to_string()),
                    t.wonder.map(|n| n.to_string())
                ])
            })
            .collect();
        let hidden: Vec<_> = g
            .rules
            .resources
            .keys()
            .filter(|r| !g.resource_visible_to(0, r.as_str()))
            .map(|r| r.to_string())
            .collect();
        out.push(
            json!({"hidden":hidden,"civ_key":civvis::mirror::civvis_civ_name(&state.seat.civ),"plots":plots,"cities":cities,"keys":keys,"unmapped":mirror.unmapped,
          "player":{"turn":g.turn,"wrap":g.map.wraps_east_west(),"government":p.government,
          "gold":p.gold,"favor":p.diplomatic_favor,"dvp":p.dvp,"civ":p.civ,"speed":g.speed}}),
        );
    }
    println!("{}", json!(out));
}

fn found_after_loss(input: &Value) -> Value {
    use civvis::game::Action;
    let tiles: TilesChunk = serde_json::from_value(input["opening"]["board"].clone()).unwrap();
    let mut snap = Snapshot::default();
    snap.merge_sweep(&tiles);
    let mut out = Vec::new();
    for order in input["orders"].as_array().unwrap() {
        let tile = |index: &Value| &tiles.plots[index.as_u64().unwrap() as usize];
        let pos = |index: &Value| offset_to_axial(tile(index).x, tile(index).y);
        let target = tile(&order["plot"]);
        let state:StateSnapshot=serde_json::from_value(json!({
            "turn":order["turn"],"seat":input["opening"]["state"]["seat"],"cities":[],
            "units":[{"id":1,"kind":"UNIT_SETTLER","x":target.x,"y":target.y,"hp":100,"moves":2,"max_moves":2}]
        })).unwrap();
        let mirror = LiveMirror::new(&snap, &state, state.seat.players, 1, 500, 0);
        let mut game = mirror.game;
        for idx in order["prior"].as_array().unwrap() {
            let at = pos(idx);
            if game.city_at(at).is_none() {
                game.place_city(0, at, None);
            }
        }
        let at = pos(&order["plot"]);
        let before = game.city_at(at).is_some();
        let result = game.apply(
            0,
            &Action::FoundCity {
                unit: mirror.uid_of[&1],
            },
        );
        out.push(
            json!({"turn":order["turn"],"plot":order["plot"],"reconstructed_roster":true,
            "present":!before && game.city_at(at).is_some(),"error":result.err()}),
        );
    }
    json!(out)
}
