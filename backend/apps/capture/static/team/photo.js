/* The photo check right after the shot (F1-18), on the phone, without internet. The same
 * method and numbers as the server (apps/media/images.py, rules.py [E]): a grey copy with its
 * long side at 640 px; blurry = variance of the 4-neighbour Laplacian below 100; too dark =
 * mean brightness below 50; too bright = above 225. The server checks again after the upload;
 * this is advice for the teammate, never a refusal. */

const LONG_SIDE = 640;
const BLUR_MIN = 100;
const DARK_MAX = 50;
const BRIGHT_MIN = 225;

async function decode(blob) {
  try {
    return await createImageBitmap(blob, { imageOrientation: "from-image" });
  } catch {
    return null; // a file the phone can't read: the server decides
  }
}

/** Quality flags for a photo: [] or some of "blurry", "too_dark", "too_bright". */
export async function checkPhoto(blob) {
  const bitmap = await decode(blob);
  if (!bitmap) return [];
  const scale = Math.min(1, LONG_SIDE / Math.max(bitmap.width, bitmap.height));
  const width = Math.max(3, Math.round(bitmap.width * scale));
  const height = Math.max(3, Math.round(bitmap.height * scale));
  const canvas =
    typeof OffscreenCanvas === "function"
      ? new OffscreenCanvas(width, height)
      : Object.assign(document.createElement("canvas"), { width, height });
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.drawImage(bitmap, 0, 0, width, height);
  bitmap.close?.();
  const { data } = context.getImageData(0, 0, width, height);
  const grey = new Float32Array(width * height);
  let sum = 0;
  for (let i = 0, p = 0; i < grey.length; i += 1, p += 4) {
    // ITU-R 601-2 luma, as Pillow's convert("L").
    const value = (data[p] * 299 + data[p + 1] * 587 + data[p + 2] * 114) / 1000;
    grey[i] = value;
    sum += value;
  }
  let n = 0;
  let mean = 0;
  let m2 = 0;
  for (let y = 1; y < height - 1; y += 1) {
    for (let x = 1; x < width - 1; x += 1) {
      const i = y * width + x;
      const lap = grey[i - width] + grey[i - 1] + grey[i + 1] + grey[i + width] - 4 * grey[i];
      n += 1;
      const delta = lap - mean;
      mean += delta / n;
      m2 += delta * (lap - mean);
    }
  }
  const flags = [];
  if (n && m2 / n < BLUR_MIN) flags.push("blurry");
  const brightness = sum / grey.length;
  if (brightness < DARK_MAX) flags.push("too_dark");
  if (brightness > BRIGHT_MIN) flags.push("too_bright");
  return flags;
}

/** The type the server accepts for a camera file ("" if none fits: the server will say so). */
export function contentType(file) {
  if (file.type) return file.type;
  const name = (file.name || "").toLowerCase();
  if (name.endsWith(".jpg") || name.endsWith(".jpeg")) return "image/jpeg";
  if (name.endsWith(".png")) return "image/png";
  if (name.endsWith(".webp")) return "image/webp";
  if (name.endsWith(".mp4")) return "video/mp4";
  if (name.endsWith(".mov")) return "video/quicktime";
  if (name.endsWith(".webm")) return "video/webm";
  if (name.endsWith(".3gp")) return "video/3gpp";
  return "";
}
