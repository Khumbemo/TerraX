import { useEffect, useState, type FormEvent } from 'react';
import { useToast } from '@terrax/ui/toast.tsx';
import { idbSet } from '@terrax/core/idb.ts';
import { usePrefs, type Background, type PanelStyle, type TelemetryView, type Theme } from '@terrax/ui/prefs.tsx';
import type { Units } from '@terrax/core/units.ts';
import { LANGUAGES, type Lang } from '@terrax/ui/i18n.ts';
import AiKeysSection from './AiKeysSection';
import GEEGuidance from './GEEGuidance';
import AboutTab from './AboutTab';
import MapSettingsTab from './MapSettingsTab';
import { TELEMETRY_VIEWS } from './SkyTelemetry';
import { SPACE_IMAGES, spaceImageUrl } from '@terrax/ui/backgrounds.ts';

export interface Target {
  lat: number;
  lon: number;
  name: string;
}

interface Props {
  initialTab?: Tab;
  target: Target;
  onTargetChange: (t: Target) => void;
  onAiChange: () => void;
  onClose: () => void;
  onStartTour?: () => void;
}

type Tab = 'settings' | 'map' | 'guide' | 'gee' | 'about';

const TABS: Tab[] = ['settings', 'map', 'guide', 'gee', 'about'];

export default function SettingsModal({ initialTab = 'settings', target, onTargetChange, onAiChange, onClose, onStartTour }: Props) {
  const notify = useToast();
  const prefs = usePrefs();
  const [tab, setTab] = useState<Tab>(initialTab);
  const [lat, setLat] = useState(String(target.lat));
  const [lon, setLon] = useState(String(target.lon));
  const [placeName, setPlaceName] = useState(target.name);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const saveTarget = (e: FormEvent) => {
    e.preventDefault();
    const la = Number(lat);
    const lo = Number(lon);
    if (!Number.isFinite(la) || la < -90 || la > 90 || !Number.isFinite(lo) || lo < -180 || lo > 180) {
      notify(prefs.t('target.invalid'), 'error');
      return;
    }
    onTargetChange({ lat: la, lon: lo, name: placeName.trim() || 'Target' });
    notify(prefs.t('target.updated'), 'success');
  };

  return (
    <div className="modal-backdrop" onMouseDown={e => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="settings-title">
        <div className="modal-head">
          <h2 id="settings-title" dir={prefs.dir}>{prefs.t('settings.title')}</h2>
          <button type="button" className="icon-btn" aria-label={prefs.t('settings.close')} onClick={onClose}>
            ✕
          </button>
        </div>
        <div className="modal-body">
          <div className="modal-tabs" role="tablist" aria-orientation="vertical" dir={prefs.dir}>
            {TABS.map(id => (
              <button key={id} type="button" role="tab" aria-selected={tab === id} className={tab === id ? 'active' : ''} onClick={() => setTab(id)}>
                {prefs.t(`settings.tab.${id}`)}
              </button>
            ))}
          </div>
          <div className="modal-content">
            {tab === 'settings' && (
              <div className="settings-stack">
                <section aria-label="Display" dir={prefs.dir}>
                  <h3>{prefs.t('prefs.display')}</h3>
                  <div className="param-row">
                    <label className="inline-select">
                      <span>{prefs.t('prefs.theme')}</span>
                      <select id="pref-theme" value={prefs.theme} onChange={e => prefs.setTheme(e.target.value as Theme)}>
                        <option value="dark">{prefs.t('prefs.dark')}</option>
                        <option value="light">{prefs.t('prefs.light')}</option>
                        <option value="galaxy">{prefs.t('prefs.galaxy')}</option>
                      </select>
                    </label>
                    <label className="inline-select">
                      <span>{prefs.t('prefs.background')}</span>
                      <select id="pref-background" value={prefs.background} onChange={e => prefs.setBackground(e.target.value as Background)}>
                        <option value="earth-night">{prefs.t('prefs.bg.earthNight')}</option>
                        <option value="earth">{prefs.t('prefs.bg.earth')}</option>
                        <option value="galaxy">{prefs.t('prefs.bg.galaxy')}</option>
                        <optgroup label={prefs.t('prefs.bg.space')}>
                          {SPACE_IMAGES.map(([id, label]) => (
                            <option key={id} value={id}>
                              {prefs.t(`prefs.bg.${id}`, label)}
                            </option>
                          ))}
                        </optgroup>
                        <option value="custom">{prefs.t('prefs.bg.custom')}</option>
                        <option value="off">{prefs.t('prefs.bg.off')}</option>
                      </select>
                    </label>
                    {prefs.background !== 'off' && (
                      <label className="inline-select">
                        <span>{prefs.t('prefs.panels')}</span>
                        <select id="pref-panels" value={prefs.panels} onChange={e => prefs.setPanels(e.target.value as PanelStyle)}>
                          <option value="clear">{prefs.t('prefs.panels.clear')}</option>
                          <option value="balanced">{prefs.t('prefs.panels.balanced')}</option>
                          <option value="solid">{prefs.t('prefs.panels.solid')}</option>
                        </select>
                      </label>
                    )}
                    {prefs.background === 'custom' && (
                      <>
                        <label className="btn btn-small" htmlFor="pref-bg-file">
                          {prefs.t('prefs.bg.choose')}
                        </label>
                        <input
                          id="pref-bg-file"
                          type="file"
                          accept="image/jpeg,image/png,image/webp"
                          hidden
                          onChange={async e => {
                            const f = e.target.files?.[0];
                            e.target.value = '';
                            if (!f) return;
                            if (f.size > 15 * 1024 * 1024) {
                              notify('Choose an image under 15 MB.', 'error');
                              return;
                            }
                            if (await idbSet('background', f)) {
                              prefs.bumpCustomBg();
                              notify('Background image saved in this browser.', 'success');
                            } else notify('This browser could not store the image.', 'error');
                          }}
                        />
                      </>
                    )}
                    <label className="inline-select">
                      <span>{prefs.t('prefs.units')}</span>
                      <select id="pref-units" value={prefs.units} onChange={e => prefs.setUnits(e.target.value as Units)}>
                        <option value="metric">{prefs.t('prefs.metric')}</option>
                        <option value="imperial">{prefs.t('prefs.imperial')}</option>
                      </select>
                    </label>
                    <label className="inline-select" title={prefs.t('prefs.telemetryHint')}>
                      <span>{prefs.t('prefs.telemetry')}</span>
                      <select id="pref-telemetry" value={prefs.telemetryView} onChange={e => prefs.setTelemetryView(e.target.value as TelemetryView)}>
                        {TELEMETRY_VIEWS.map(([id, label]) => (
                          <option key={id} value={id}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="inline-select">
                      <span>{prefs.t('prefs.language')}</span>
                      <select id="pref-lang" value={prefs.lang} onChange={e => prefs.setLang(e.target.value as Lang)}>
                        {LANGUAGES.map(([code, native, english]) => (
                          <option key={code} value={code} lang={code}>
                            {code === 'en' ? native : `${native} (${english})`}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="check" title={prefs.t('prefs.introHint')}>
                      <input id="pref-intro" type="checkbox" checked={prefs.intro} onChange={e => prefs.setIntro(e.target.checked)} />
                      <span>{prefs.t('prefs.intro')}</span>
                    </label>
                    {onStartTour && (
                      <button type="button" id="start-tour" className="btn btn-small" onClick={onStartTour}>
                        {prefs.t('prefs.tour')}
                      </button>
                    )}
                  </div>
                  <div className="bg-gallery" role="radiogroup" aria-label={prefs.t('prefs.bg.space')}>
                    {SPACE_IMAGES.map(([id, label]) => (
                      <button
                        key={id}
                        type="button"
                        role="radio"
                        aria-checked={prefs.background === id}
                        className={`bg-thumb${prefs.background === id ? ' active' : ''}`}
                        data-bg={id}
                        onClick={() => prefs.setBackground(id)}
                      >
                        <img src={spaceImageUrl(id, true)} alt="" loading="lazy" width={192} height={108} />
                        <span>{prefs.t(`prefs.bg.${id}`, label)}</span>
                      </button>
                    ))}
                  </div>
                  <p className="field-hint">{prefs.t('prefs.unitsNote')}</p>
                  <p className="field-hint">{prefs.t('prefs.bgNote')}</p>
                  <p className="field-hint">{prefs.t('prefs.spaceNote')}</p>
                </section>
                <section aria-label="Assistant">
                  <h3>Assistant</h3>
                  <p className="field-hint">
                    The built-in assistant is always on. It answers from checked help text and from your computed results, without internet, account or key.
                  </p>
                </section>
                <AiKeysSection onAiChange={onAiChange} />

                <section dir={prefs.dir}>
                  <h3>{prefs.t('target.title')}</h3>
                  <form onSubmit={saveTarget} className="target-form">
                    <label>
                      <span>{prefs.t('target.name')}</span>
                      <input id="target-name" value={placeName} maxLength={60} onChange={e => setPlaceName(e.target.value)} />
                    </label>
                    <label>
                      <span>{prefs.t('target.lat')}</span>
                      <input id="target-lat" inputMode="decimal" value={lat} onChange={e => setLat(e.target.value)} />
                    </label>
                    <label>
                      <span>{prefs.t('target.lon')}</span>
                      <input id="target-lon" inputMode="decimal" value={lon} onChange={e => setLon(e.target.value)} />
                    </label>
                    <button type="submit" className="btn btn-primary">
                      {prefs.t('target.update')}
                    </button>
                  </form>
                  <p className="field-hint">{prefs.t('target.hint')}</p>
                </section>
              </div>
            )}

            {tab === 'map' && <MapSettingsTab />}

            {tab === 'guide' && (
              <div className="prose">
                <h3>How TerraX works</h3>
                <p>
                  TerraX is a set of tools: Forest loss, Carbon &amp; biomass, Canopy height, Land survey, Residential plot, Weather &amp; climate, Satellite imagery, Radar,
                  Water &amp; floods, Land cover, Terrain, and Space &amp; aerial photos. Files you add are uploaded to the TerraX server, which runs each analysis in Python (rasterio, GeoPandas, scikit-learn,
                  SciPy) as a background job. Only you (and the server's administrators) can see your uploads and results; a guest's are kept for 72 hours by default, an account's for 30 days. The assistant answers on that server. Only if you add a key for an online AI and ask for an interpretation or use the
                  assistant, the server sends the computed results (and for tables a sample of up to 150 rows) to the AI provider of the key in use.
                </p>
                <h4>Forest loss</h4>
                <p>
                  Two-date NDVI change: forest is NDVI above your threshold on the earlier image, loss is a drop in NDVI beyond your threshold. Areas use real ground
                  units for the file's CRS. Hansen Global Forest Change lossyear tiles are summarised by year, optionally inside a treecover2000 baseline.
                </p>
                <h4>Land survey</h4>
                <p>
                  Boundaries and tracks are measured on the WGS84 ellipsoid through UTM with scale-factor correction. Bearings are true (great-circle) bearings; magnetic
                  bearings differ by the local declination.
                </p>
                <h4>Terrain and imagery</h4>
                <p>
                  Slope and aspect use Horn's method. Spectral indices use published formulas with the bands you assign; indices that need absolute reflectance detect
                  values scaled by 10,000. Ordinary photos only support visible-band estimates (ExG, VARI).
                </p>
                <h4>Tables</h4>
                <p>
                  TerraX finds the date column (ISO dates, day-first or month-first dates, year-day such as 2014-043, or a year column) and the numeric columns. For
                  each variable it reports mean, SD, median, IQR and range, runs a two-sided Mann–Kendall trend test with the Theil–Sen slope per year, and shows the
                  mean for each calendar month when the record spans two or more years.
                </p>
                <h4>Value classes</h4>
                <p>
                  Recognised variables are classified with a stated basis: indicative USGS ranges for NDVI, IMD 24-hour categories for daily rainfall, descriptive °C
                  bands for temperature, and indicative ranges for ET, solar radiation and humidity. Anything else is split into quartiles of the data. ET totals over
                  multi-day intervals (such as MODIS 8-day ET) are converted to mm/day first.
                </p>
                <h4>GeoTIFFs</h4>
                <p>
                  Statistics skip no-data and NaN pixels. Rasters are analysed at full resolution up to the server’s pixel budget (100 million by default, 25 million
                  for DEMs), and TerraX says when it resamples. Any CRS that PROJ can convert to WGS84 is placed on the map, and its areas and slopes are measured in
                  metres. With two or more bands you can compute NDVI = (NIR − Red) / (NIR + Red).
                </p>
                <h4>Limits</h4>
                <p>
                  The Mann–Kendall test assumes independent observations; seasonal or autocorrelated series can look significant when they are not. Class thresholds are
                  indicative and vary by sensor, season and region.
                </p>
              </div>
            )}

            {tab === 'gee' && <GEEGuidance />}

            {tab === 'about' && <AboutTab />}
          </div>
        </div>
      </div>
    </div>
  );
}
