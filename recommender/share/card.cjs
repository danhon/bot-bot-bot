"use strict";

const path = require("node:path");
const { createCanvas, GlobalFonts } = require("@napi-rs/canvas");

const WIDTH = 1200;
const HEIGHT = 630;
const COLOR = {
  background: "#08070a", panel: "#121018", amber: "#ffb578",
  lilac: "#c7b0f4", coral: "#f29494", blue: "#a8cbff", white: "#f4eff9",
};
const DISPLAY = "Antonio";
const BODY = "DejaVu Sans";

if (!GlobalFonts.registerFromPath(path.join(__dirname, "antonio-700.ttf"), DISPLAY)) {
  throw new Error("Cannot load the Antonio font for vacancy cards");
}

function wrap(context, text, width) {
  const lines = [];
  let line = "";
  for (const word of text.trim().split(/\s+/u)) {
    const next = line ? line + " " + word : word;
    if (line && context.measureText(next).width > width) {
      lines.push(line);
      line = word;
    } else {
      line = next;
    }
  }
  lines.push(line);
  return lines;
}

function fittedText(context, text, { x, y, width, height, size, family, color }) {
  context.fillStyle = color;
  for (let fontSize = size; fontSize >= 16; fontSize -= 2) {
    context.font = `700 ${fontSize}px "${family}"`;
    const lines = wrap(context, text, width);
    const lineHeight = Math.ceil(fontSize * (family === DISPLAY ? 1.3 : 1.2));
    if (lines.length * lineHeight > height || lines.some(line => context.measureText(line).width > width)) continue;
    for (const [index, line] of lines.entries()) context.fillText(line, x, y + index * lineHeight);
    return;
  }
  throw new Error("A vacancy card field does not fit");
}

function roundedRect(context, color, x, y, width, height, radii) {
  context.fillStyle = color;
  context.beginPath();
  context.roundRect(x, y, width, height, radii);
  context.fill();
}

function label(context, text, x, y, color = COLOR.lilac) {
  context.fillStyle = color;
  context.font = `700 19px "${BODY}"`;
  context.fillText(text, x, y);
}

function renderCard(assignment) {
  const canvas = createCanvas(WIDTH, HEIGHT);
  const context = canvas.getContext("2d");
  context.textBaseline = "top";
  context.fillStyle = COLOR.background;
  context.fillRect(0, 0, WIDTH, HEIGHT);

  roundedRect(context, COLOR.lilac, 48, 44, 682, 244, [55, 0, 0, 0]);
  roundedRect(context, COLOR.background, 167, 76, 989, 260, [36, 0, 0, 0]);
  roundedRect(context, COLOR.coral, 740, 44, 166, 32, 0);
  roundedRect(context, COLOR.amber, 916, 44, 144, 32, 0);
  roundedRect(context, COLOR.blue, 1070, 44, 82, 32, [0, 16, 16, 0]);
  roundedRect(context, COLOR.amber, 48, 296, 119, 112, 0);
  roundedRect(context, COLOR.coral, 48, 416, 119, 81, 0);
  roundedRect(context, COLOR.blue, 48, 505, 119, 80, [0, 0, 0, 38]);
  roundedRect(context, COLOR.blue, 146, 570, 1006, 15, [0, 8, 8, 0]);
  roundedRect(context, COLOR.panel, 188, 372, 964, 181, [0, 22, 0, 0]);

  label(context, "STARFLEET JOBS", 211, 103, COLOR.blue);
  label(context, assignment.rank.toUpperCase(), 211, 144);
  fittedText(context, assignment.role.toUpperCase(), {
    x: 211, y: 182, width: 918, height: 179, size: 82, family: DISPLAY, color: COLOR.amber,
  });
  label(context, "SPECIALTY", 211, 389);
  fittedText(context, assignment.specialty, {
    x: 211, y: 414, width: 912, height: 62, size: 32, family: BODY, color: COLOR.white,
  });
  label(context, "POSTING", 211, 482);
  fittedText(context, assignment.posting, {
    x: 211, y: 507, width: 912, height: 42, size: 32, family: BODY, color: COLOR.white,
  });
  return canvas.toBuffer("image/png");
}

module.exports = { WIDTH, HEIGHT, renderCard };
