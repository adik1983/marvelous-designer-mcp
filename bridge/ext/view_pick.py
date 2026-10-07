"""Pick patterns from a position of MD's live 3D or 2D view (pattern.pick): GetPatternIndexFrom3DView / 2DView.

Live MD 2026.1.219 (probe 2026-10-07): both take view coordinates of the live window, not
pattern millimetres or normalised values. 2D: window points of the 2D pattern view (y down; the skirt pieces answered at
x 800..1500, y 400..800). 3D: viewport units with y growing upwards; against a 1360x1408 view.capture3d thumbnail of the
same camera the jacket mapped linearly (x_view = 0.554 * x_img - 64.5, y_view = 1210.6 - 0.546 * y_img), but scale and
offset follow MD's current window size, which no API reports. scan therefore samples the view on a grid and reports
where each pattern is, so a caller can locate pieces without knowing the window size. Read-only, -1 = no pattern.
"""

BridgeError = core.BridgeError  # noqa: F821  (injected by the dispatcher loader)
MAX_SAMPLES = 6000


class Commands:
    def pattern_pick(self, command):
        view = command["view"]
        native = "GetPatternIndexFrom3DView" if view == "3d" else "GetPatternIndexFrom2DView"
        count = self.before["pattern_count"]
        names = {}

        def pick(x, y):
            index = self.api("pattern_api", native, float(x), float(y))
            if not isinstance(index, int) or isinstance(index, bool):
                raise BridgeError("verification_failed", "Native " + native + " returned a non-integer", {"native_return": repr(index)[:100]})
            if not 0 <= index < count:
                return None
            if index not in names:
                names[index] = self.api("pattern_api", "GetPatternPieceName", index)
            return index

        if "points" in command and "scan" in command:
            raise BridgeError("invalid_arguments", "Give points or scan, not both")
        if "points" in command:
            picks = []
            for item in command["points"]:
                index = pick(item["x"], item["y"])
                picks.append({"x": item["x"], "y": item["y"], "pattern": index, "name": names.get(index)})
            result = {"view": view, "native_call": native, "picks": picks}
        elif "scan" in command:
            scan = command["scan"]
            step = float(scan.get("step", 20))
            xs = [scan["x_from"] + step * k for k in range(int((scan["x_to"] - scan["x_from"]) / step) + 1)]
            ys = [scan["y_from"] + step * k for k in range(int((scan["y_to"] - scan["y_from"]) / step) + 1)]
            if not xs or not ys or len(xs) * len(ys) > MAX_SAMPLES:
                raise BridgeError("invalid_arguments", "scan needs 1..%d samples (x_to >= x_from, y_to >= y_from, larger step)" % MAX_SAMPLES,
                                  {"samples": len(xs) * len(ys)})
            found = {}
            for y in ys:
                self.check_deadline("view pick scan", reserve=0.5)
                for x in xs:
                    index = pick(x, y)
                    if index is not None:
                        found.setdefault(index, []).append((x, y))
            regions = [{"pattern": index, "name": names[index], "samples": len(points),
                        "bbox": {"x_min": min(p[0] for p in points), "x_max": max(p[0] for p in points),
                                 "y_min": min(p[1] for p in points), "y_max": max(p[1] for p in points)},
                        "centroid": {"x": round(sum(p[0] for p in points) / len(points), 2), "y": round(sum(p[1] for p in points) / len(points), 2)}}
                       for index, points in sorted(found.items())]
            result = {"view": view, "native_call": native, "samples": len(xs) * len(ys), "step": step, "regions": regions}
        else:
            raise BridgeError("invalid_arguments", "Give points or scan")
        result["coordinates"] = ("3D: live viewport units, y up; scale/offset follow MD's window size" if view == "3d"
                                 else "2D: window points of the live 2D pattern view, y down")
        return result, self.verification("observed", ["native_index_returned", "index_within_pattern_count"], "native_return_only",
                                         ["mapping to a capture image (depends on MD's window size)"])


HANDLERS = {"pattern.pick": "pattern_pick"}
