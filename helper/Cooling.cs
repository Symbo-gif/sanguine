// How fan speeds are decided. No hardware access here, so tests/CoolingTests.cs can simulate it.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;

class Refused : Exception { public Refused(string m) : base(m) { } }

class Curve
{
    public const int MinFan = 30;        // never let a setting stop a fan
    public string Source;                // cpu, gpu or hotter
    public int[][] Points;               // {temperature, speed %}, both rising

    public static Curve Parse(object value)
    {
        var d = value as IDictionary<string, object>;
        object source, points;
        if (d == null || !d.TryGetValue("source", out source) || !d.TryGetValue("points", out points))
            throw new Refused("Not a fan curve");
        if (!new[] { "cpu", "gpu", "hotter" }.Contains(source as string)) throw new Refused("Unknown temperature source");
        var list = points as IEnumerable;
        if (list == null || points is string) throw new Refused("Not a fan curve");
        var parsed = new List<int[]>();
        foreach (object p in list)
        {
            var pair = p is string ? null : p as IEnumerable;
            object[] v = pair == null ? new object[0] : pair.Cast<object>().ToArray();
            if (v.Length != 2 || !(v[0] is int) || !(v[1] is int)) throw new Refused("Each point needs a temperature and a speed");
            int t = (int)v[0], speed = (int)v[1];
            if (t < 20 || t > 100 || speed < MinFan || speed > 100)
                throw new Refused("Points must be within 20 to 100 degrees and " + MinFan + " to 100%");
            if (parsed.Count > 0 && (t <= parsed.Last()[0] || speed < parsed.Last()[1]))
                throw new Refused("A curve can't go down as it gets hotter");
            parsed.Add(new[] { t, speed });
        }
        if (parsed.Count < 2 || parsed.Count > 8) throw new Refused("A curve needs 2 to 8 points");
        return new Curve { Source = (string)source, Points = parsed.ToArray() };
    }

    public double At(double t)
    {
        if (t <= Points[0][0]) return Points[0][1];
        for (int i = 1; i < Points.Length; i++)
            if (t <= Points[i][0])
            {
                int[] a = Points[i - 1], b = Points[i];
                return a[1] + (b[1] - a[1]) * (t - a[0]) / (b[0] - a[0]);
            }
        return Points.Last()[1];
    }

    public float? Read(float? cpu, float? gpu)
    {
        if (Source == "cpu") return cpu;
        if (Source == "gpu") return gpu;
        return cpu == null ? gpu : gpu == null ? cpu : Math.Max(cpu.Value, gpu.Value);
    }

    public Dictionary<string, object> Plain()
    {
        return new Dictionary<string, object> { { "source", Source }, { "points", Points } };
    }
}

class FanPlan
{
    public int? Manual;
    public Curve Curve;                  // kept while not in use, so it can be switched back on
    public bool OnCurve;
    double? felt, level;

    public string Mode { get { return OnCurve ? "curve" : Manual != null ? "manual" : "auto"; } }

    public void Use(int? manual, bool curve) { Manual = manual; OnCurve = curve; felt = level = null; }

    // Called once a second. Processor temperature jumps about, so rises are eased in over a
    // few seconds, falls wait for a 3 degree drop, and the speed itself moves gradually.
    public int? Step(float? cpu, float? gpu)
    {
        if (!OnCurve) return Manual;
        float? now = Curve.Read(cpu, gpu);
        if (now == null) { felt = level = null; return null; }
        if (felt == null) felt = now;
        else if (now > felt) felt += (now - felt) * 0.35;
        else if (now < felt - 3) felt -= Math.Min(1.0, felt.Value - 3 - now.Value);
        double goal = Curve.At(felt.Value);
        level = level == null ? goal : level + Math.Max(-2, Math.Min(8, goal - level.Value));
        return (int)Math.Round(level.Value);
    }
}

// Overrides that apply to every fan.
class Guard
{
    public const float CpuHot = 95, GpuHot = 87, CoolBy = 10;
    public bool Max, TooHot;
    int blind;                           // seconds without a processor temperature

    public void Look(float? cpu, float? gpu)
    {
        blind = cpu == null ? blind + 1 : 0;
        if (cpu >= CpuHot || gpu >= GpuHot) TooHot = true;
        else if (TooHot && !(cpu > CpuHot - CoolBy) && !(gpu > GpuHot - CoolBy)) TooHot = false;
    }

    // null hands the fan back to automatic.
    public int? Apply(int? wanted)
    {
        if (blind > 15) return null;
        if (Max) return 100;
        return wanted != null && TooHot ? 100 : wanted;
    }
}
