import { test } from "node:test";
import assert from "node:assert/strict";
import { searchHistory, stateLabel } from "../mods/desk-home/history.js";

const ITEMS = [
  { id: "teams:1", source: "Teams", account: "Globex Teams", who: "Tess Moreno", title: "Tess Moreno", text: "reps lack the import from orders", state: "answered" },
  { id: "wa:1", source: "WhatsApp", account: "WhatsApp", who: "Jo Globex", title: "Jo Globex", text: "👍", state: "done" },
  { id: "gmail:a:1", source: "Gmail", account: "robin@acme.example", who: "Ana Ruiz", title: "November invoice", text: "can you send it?", state: "waiting" },
];

test("searchHistory: every word, any order, any field, case ignored", () => {
  assert.deepEqual(searchHistory(ITEMS, "").map((m) => m.id), ["teams:1", "wa:1", "gmail:a:1"]);
  assert.deepEqual(searchHistory(ITEMS, "  ").map((m) => m.id), ["teams:1", "wa:1", "gmail:a:1"]);
  assert.deepEqual(searchHistory(ITEMS, "orders TESS").map((m) => m.id), ["teams:1"]);
  assert.deepEqual(searchHistory(ITEMS, "invoice").map((m) => m.id), ["gmail:a:1"]);
  assert.deepEqual(searchHistory(ITEMS, "whatsapp").map((m) => m.id), ["wa:1"]);
  assert.deepEqual(searchHistory(ITEMS, "acme.example").map((m) => m.id), ["gmail:a:1"]);
  assert.deepEqual(searchHistory(ITEMS, "tess invoice"), []);
  assert.deepEqual(searchHistory(null, "x"), []);
  assert.deepEqual(searchHistory([{ id: "x" }], "undefined"), []); // missing fields are not the word "undefined"
});

test("stateLabel", () => {
  assert.equal(stateLabel("waiting"), "Waiting");
  assert.equal(stateLabel("answered"), "Answered");
  assert.equal(stateLabel("done"), "Done");
  assert.equal(stateLabel(""), null);
  assert.equal(stateLabel(undefined), null);
});
