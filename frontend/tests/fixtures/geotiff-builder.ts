// Builds a small uncompressed single-band uint16 GeoTIFF (little endian) in a projected CRS. Test use only.
export function geotiffU16(values: number[][], opts: { epsg: number; left: number; top: number; res: number }): Buffer {
  const h = values.length;
  const w = values[0].length;
  const pixels = Buffer.alloc(w * h * 2);
  values.flat().forEach((v, i) => pixels.writeUInt16LE(v, i * 2));
  const doubles = (xs: number[]) => {
    const b = Buffer.alloc(xs.length * 8);
    xs.forEach((x, i) => b.writeDoubleLE(x, i * 8));
    return b;
  };
  const shorts = (xs: number[]) => {
    const b = Buffer.alloc(xs.length * 2);
    xs.forEach((x, i) => b.writeUInt16LE(x, i * 2));
    return b;
  };
  const long = (x: number) => {
    const b = Buffer.alloc(4);
    b.writeUInt32LE(x, 0);
    return b;
  };
  // GeoKeys: projected model (1024 = 1), pixel is area (1025 = 1), the projected CRS (3072).
  const geoKeys = shorts([1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 1, 3072, 0, 1, opts.epsg]);
  const SHORT = 3;
  const LONG = 4;
  const DOUBLE = 12;
  const entries: { tag: number; type: number; count: number; data: Buffer }[] = [
    { tag: 256, type: SHORT, count: 1, data: shorts([w]) },
    { tag: 257, type: SHORT, count: 1, data: shorts([h]) },
    { tag: 258, type: SHORT, count: 1, data: shorts([16]) },
    { tag: 259, type: SHORT, count: 1, data: shorts([1]) },
    { tag: 262, type: SHORT, count: 1, data: shorts([1]) },
    { tag: 273, type: LONG, count: 1, data: long(0) }, // strip offset, set below
    { tag: 277, type: SHORT, count: 1, data: shorts([1]) },
    { tag: 278, type: SHORT, count: 1, data: shorts([h]) },
    { tag: 279, type: LONG, count: 1, data: long(pixels.length) },
    { tag: 339, type: SHORT, count: 1, data: shorts([1]) },
    { tag: 33550, type: DOUBLE, count: 3, data: doubles([opts.res, opts.res, 0]) },
    { tag: 33922, type: DOUBLE, count: 6, data: doubles([0, 0, 0, opts.left, opts.top, 0]) },
    { tag: 34735, type: SHORT, count: geoKeys.length / 2, data: geoKeys },
  ];
  const ifdStart = 8;
  const ifdLen = 2 + entries.length * 12 + 4;
  let extra = Buffer.alloc(0);
  const head = Buffer.alloc(ifdLen);
  head.writeUInt16LE(entries.length, 0);
  const extraStart = ifdStart + ifdLen;
  const pixelStart = extraStart + entries.reduce((n, e) => n + (e.data.length > 4 ? e.data.length : 0), 0);
  entries[5].data = long(pixelStart);
  entries.forEach((e, i) => {
    const o = 2 + i * 12;
    head.writeUInt16LE(e.tag, o);
    head.writeUInt16LE(e.type, o + 2);
    head.writeUInt32LE(e.count, o + 4);
    if (e.data.length <= 4) e.data.copy(head, o + 8);
    else {
      head.writeUInt32LE(extraStart + extra.length, o + 8);
      extra = Buffer.concat([extra, e.data]);
    }
  });
  const header = Buffer.from([0x49, 0x49, 42, 0, ifdStart, 0, 0, 0]);
  return Buffer.concat([header, head, extra, pixels]);
}
