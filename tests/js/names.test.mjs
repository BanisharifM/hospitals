import test from "node:test";
import assert from "node:assert/strict";
import { makeNameCase, sharedWords, NAME_MISMATCH_BELOW } from "../../assets/js/names.js";

const nameCase = makeNameCase([]);

test("nameCase fixes capitalization", () => {
  const cases = [
    ["SAN JOSÉ", "San José"],
    ["SAN JOSE\u0301", "San Jose\u0301"],
    ["ST LUKES HOSPITAL OF THE VALLEY", "St Lukes Hospital of the Valley"],
    ["mercy medical ctr", "Mercy Medical CTR"],
    ["  spaced   out  name ", "Spaced Out Name"],
    ["12345-6789 Example Hospital", "Example Hospital"],
    ["UCSF Medical Center", "UCSF Medical Center"],
    ["", ""],
  ];
  for (const [input, want] of cases) assert.equal(nameCase(input), want, input);
  assert.equal(nameCase(null), "");
});

test("the Mc rule keeps the capital, leaves acronyms and short words alone", () => {
  assert.equal(nameCase("McFarland Hospital"), "McFarland Hospital");
  assert.equal(nameCase("Mcfarland Hospital"), "McFarland Hospital");
  assert.equal(nameCase("Mch Hospital"), "MCH Hospital");
  assert.equal(nameCase("Mcab Hospital"), "Mcab Hospital");
});

test("spellings are learned from mixed-case names in the data", () => {
  assert.equal(makeNameCase(["SantéVie"])("SANTÉVIE"), "SantéVie");
  const learned = makeNameCase(["AdventHealth Orlando", "AdventHealth Tampa", "ADVENTHEALTH SOMEWHERE"]);
  assert.equal(learned("ADVENTHEALTH WINTER PARK"), "AdventHealth Winter Park");
  assert.equal(nameCase("ADVENTHEALTH WINTER PARK"), "Adventhealth Winter Park");
});

test("names that fit together are not flagged", () => {
  const pairs = [
    ["Connecticut Childrens Medical Center", "Connecticut Children's Medical Center"],
    ["St Johns Hospital", "St. John's Hospital"],
    ["Smith Mem Hosp", "Smith Memorial Hospital"],
    ["Mcleod Regional Medical Center-Pee Dee", "McLeod Regional Medical Center"],
    ["Houston Methodist Hospital", "Houston Methodist West Hospital"],
    ["", ""],
    ["Hospital", "Medical Center"],
    ["Childrens Hospital", "Children's Hospital"],
    ["Univ Hospital", "University Hospital"],
  ];
  for (const [a, b] of pairs) assert.ok(sharedWords(a, b) >= NAME_MISMATCH_BELOW, `${a} | ${b}`);
});

test("names that share nothing are flagged", () => {
  const pairs = [
    ["Mercy Medical Ctr", "Saint Francis Hospital and Medical Center"],
    ["Siloam Springs Regional Hospital", "Freeman Neosho Hospital Inpatient Swing Bed"],
    ["Trinity Hospital", "Mountain Communities Healthcare District"],
    ["Mercy Regional Medical Center", "Saint Francis Regional Hospital"],
  ];
  for (const [a, b] of pairs) assert.ok(sharedWords(a, b) < NAME_MISMATCH_BELOW, `${a} | ${b}`);
});

test("the overlap is measured against the shorter name", () => {
  assert.equal(sharedWords("Alpha Beta", "Alpha Beta Gamma Delta"), 1);
  assert.equal(sharedWords("Alpha Beta", "Alpha Gamma Delta"), 0.5);
});
