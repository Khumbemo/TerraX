import assert from 'node:assert/strict';
import { test } from 'node:test';
import { existsSync } from 'node:fs';
import { browserLang, EN, LANG_CODES, LANGUAGES, RTL, translate, type Messages } from '@terrax/ui/i18n.ts';
import { tools } from '@terrax/ui/registry.ts';
import '../src/tools';
import { ACRES_PER_HA, M2HA_TO_FT2ACRE, T_HA_TO_STON_ACRE, areaHa, cellSize, elevationM, lengthM, perHa } from '@terrax/core/units.ts';

test('unit conversions match published factors', () => {
  assert.ok(Math.abs(ACRES_PER_HA - 10_000 / 4046.8564224) < 1e-9);
  assert.ok(Math.abs(T_HA_TO_STON_ACRE - 0.44609) < 1e-5); // 1 t/ha = 0.44609 short tons/acre
  assert.ok(Math.abs(M2HA_TO_FT2ACRE - 4.356) < 1e-3); // 1 m²/ha = 4.356 ft²/acre
  assert.equal(areaHa(1, 'imperial'), '2.471 acres');
  assert.equal(areaHa(2.5, 'metric'), '2.5 ha');
  assert.equal(lengthM(1609.344, 'imperial'), '1 mi');
  assert.equal(lengthM(30.48, 'imperial'), '100 ft');
  assert.equal(elevationM(1000, 'imperial'), '3,280.8 ft');
  assert.equal(perHa(100, 't', 'imperial', ' C'), '44.61 US tons C/acre');
  assert.equal(perHa(100, 't', 'metric', ' C'), '100 t C/ha');
});

test('every language has every interface string, keeps placeholders and falls back cleanly', async () => {
  // The English tool texts are in the tools' own packages.
  const english: Messages = { ...EN };
  for (const { id, name, group, summary } of tools()) Object.assign(english, { [`tool.${id}.name`]: name, [`tool.${id}.group`]: group, [`tool.${id}.summary`]: summary });
  const placeholders = (v: string) => (v.match(/\{\w+\}/g) ?? []).sort().join();
  for (const [code] of LANGUAGES) {
    if (code === 'en') continue;
    const file = new URL(`../packages/ui/src/locales/${code}.ts`, import.meta.url);
    assert.ok(existsSync(file), `no translation file for ${code}`);
    const m: Messages = (await import(file.href)).default;
    assert.deepEqual(Object.keys(m).sort(), Object.keys(english).sort(), `${code}: keys differ from English`);
    for (const [k, v] of Object.entries(m)) {
      assert.ok(v.trim(), `${code}: empty ${k}`);
      assert.equal(placeholders(v), placeholders(english[k] || v), `${code}: placeholders in ${k}`);
    }
  }
  const hi: Messages = (await import('@terrax/ui/locales/hi.ts')).default;
  assert.equal(translate(hi, 'nav.tools'), 'टूल');
  assert.equal(translate(hi, 'gate.signedIn', '', { email: 'a@b.org' }), 'a@b.org के रूप में साइन इन है।');
  assert.equal(translate(hi, 'tool.forest.name', 'Forest loss'), hi['tool.forest.name']);
  assert.equal(translate(EN, 'tool.forest.name', 'Forest loss'), 'Forest loss');
  assert.equal(translate(hi, 'no.such.key', 'fallback'), 'fallback');
  assert.equal(browserLang(['pt-BR', 'en']), 'pt');
  assert.equal(browserLang(['nl-NL']), 'en');
  assert.ok(RTL.every(l => LANG_CODES.includes(l)));
});

test('cell size: one length for square cells, width × height otherwise', () => {
  assert.equal(cellSize([30, 30], 'metric'), '30 m');
  assert.equal(cellSize([30, 30.2], 'metric'), '30.1 m'); // within 1 %
  assert.equal(cellSize([25.1, 27.7], 'metric'), '25.1 m × 27.7 m');
  assert.equal(cellSize([30.48, 30.48], 'imperial'), '100 ft');
});
