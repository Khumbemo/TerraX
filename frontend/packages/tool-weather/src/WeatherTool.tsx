import { lazyRetry } from '@terrax/ui/chunks.ts';
import DataWorkspace from '@terrax/ui/data/DataWorkspace.tsx';
import type { ToolProps } from '@terrax/ui/registry.ts';

const LiveDataPanel = lazyRetry(() => import('./LiveDataPanel'));

const SAMPLES = [
  { file: 'precipitation_data.csv', label: 'Rainfall' },
  { file: 'monthly_climate_1990_2024_synthetic.csv', label: 'Monthly climate 1990–2024' },
  { file: 'temp_humidity_data.csv', label: 'Temperature & humidity' },
  { file: 'evapotranspiration_data.csv', label: 'Evapotranspiration' },
  { file: 'solar_radiation_data.csv', label: 'Solar radiation' },
  { file: 'lst_data.csv', label: 'Land surface temperature' },
];

export default function WeatherTool({ onOutput, boundary, target, openFetch }: ToolProps) {
  return (
    <DataWorkspace
      tool="weather"
      intro="Upload station or reanalysis time series (for example IMD, CHIRPS, ERA5, SMAP or MODIS exports) with a date column: rainfall, temperature, humidity, soil moisture, evapotranspiration or radiation. A climate GeoTIFF (one variable per band) also works."
      label="Climate time series or grid"
      hint="CSV · TSV · Excel · GeoTIFF"
      accept=".csv,.tsv,.txt,.xlsx,.xls,.tif,.tiff"
      samples={SAMPLES}
      onOutput={onOutput}
      boundary={boundary}
      panels={load => <LiveDataPanel target={target} onTable={load.table} defaultOpen={openFetch} />}
    />
  );
}
