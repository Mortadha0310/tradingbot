import type { Config } from "tailwindcss";

export default {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: { 950: "#07090B", 900: "#0B0E12", 850: "#0F1318", 800: "#13181E", 750: "#181E26", 700: "#1F2630", 600: "#2A3340" },
        fog: { 100: "#E8EAED", 300: "#B4BAC4", 400: "#8A93A1", 500: "#667080", 600: "#4B5361" },
        brass: { 300: "#F5CE7A", 400: "#EDB450", 500: "#D99A2B", 900: "#2A2112" },
        long: { 300: "#7DEBB9", 400: "#3DDC97", 500: "#22B77A", 900: "#0E2A20" },
        short: { 300: "#FF9A90", 400: "#FF6B5E", 500: "#E5483B", 900: "#2E1513" },
        signal: { 400: "#6CA8FF", 900: "#132238" },
      },
      fontFamily: {
        sans: ['"IBM Plex Sans"', "system-ui", "sans-serif"],
        mono: ['"IBM Plex Mono"', "ui-monospace", "monospace"],
      },
      fontSize: { "2xs": ["10.5px", "14px"] },
      keyframes: {
        pulseDot: { "0%,100%": { opacity: "1", transform: "scale(1)" }, "50%": { opacity: ".35", transform: "scale(.8)" } },
        flashUp: { "0%": { backgroundColor: "rgba(61,220,151,.18)" }, "100%": { backgroundColor: "transparent" } },
        flashDown: { "0%": { backgroundColor: "rgba(255,107,94,.18)" }, "100%": { backgroundColor: "transparent" } },
        rise: { "0%": { opacity: "0", transform: "translateY(4px)" }, "100%": { opacity: "1", transform: "none" } },
      },
      animation: {
        pulseDot: "pulseDot 1.6s ease-in-out infinite",
        flashUp: "flashUp .9s ease-out",
        flashDown: "flashDown .9s ease-out",
        rise: "rise .35s ease-out both",
      },
    },
  },
  plugins: [],
} satisfies Config;
