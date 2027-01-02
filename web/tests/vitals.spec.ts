import { expect, test } from "@playwright/test";
import { browserName, burst, slowest } from "../src/vitals";

test("layout shifts count by their worst burst", () => {
  expect(burst([])).toBe(0);
  expect(burst([{ at: 0, value: 0.1 }, { at: 900, value: 0.1 }, { at: 2000, value: 0.15 }])).toBeCloseTo(0.2);
  // A burst ends after five seconds even if the shifts go on.
  expect(burst(Array.from({ length: 12 }, (_, i) => ({ at: i * 900, value: 0.01 })))).toBeCloseTo(0.06);
});

test("the slowest interaction leaves out one of every fifty", () => {
  expect(slowest([])).toBeUndefined();
  expect(slowest([10, 300, 20])).toBe(300);
  expect(slowest([...Array<number>(49).fill(20), 300])).toBe(20);
});

test("a browser is named without the rest of its user agent", () => {
  expect(browserName("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36")).toBe("Chrome 150");
  expect(browserName("Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/150.0.0.0 Safari/537.36 Edg/150.0.1.2")).toBe("Edge 150");
  expect(browserName("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605 Version/19.0 Mobile/15E148 Safari/604.1")).toBe("Safari 19 mobile");
  expect(browserName("curl/8")).toBe("unknown");
});
