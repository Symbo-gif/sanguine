// Simulates the helper's fan decisions. Run tests\run-cooling-tests.ps1
using System;
using System.Collections.Generic;
using System.Web.Script.Serialization;

static class CoolingTests
{
    static int failed, passed;
    static void Check(string what, bool ok) { if (ok) passed++; else { failed++; Console.WriteLine("FAIL " + what); } }

    static Curve Make(string json) { return Curve.Parse(new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(json)); }

    static void Bad(string what, string json)
    {
        try { Make(json); Check(what, false); } catch (Refused) { Check(what, true); }
    }

    static int Main()
    {
        const string good = "{\"source\":\"cpu\",\"points\":[[40,30],[60,50],[80,100]]}";
        Curve c = Make(good);
        Check("below first", c.At(10) == 30); Check("on a point", c.At(60) == 50);
        Check("between", c.At(50) == 40 && c.At(70) == 75); Check("above last", c.At(99) == 100);

        Bad("too slow", "{\"source\":\"cpu\",\"points\":[[40,0],[60,50]]}");
        Bad("falls", "{\"source\":\"cpu\",\"points\":[[40,60],[60,50]]}");
        Bad("same temperature", "{\"source\":\"cpu\",\"points\":[[40,40],[40,50]]}");
        Bad("one point", "{\"source\":\"cpu\",\"points\":[[40,40]]}");
        Bad("too hot a point", "{\"source\":\"cpu\",\"points\":[[40,40],[120,50]]}");
        Bad("text", "{\"source\":\"cpu\",\"points\":\"4050\"}"); Bad("text point", "{\"source\":\"cpu\",\"points\":[\"ab\",\"cd\"]}");
        Bad("source", "{\"source\":\"moon\",\"points\":[[40,30],[60,50]]}"); Bad("empty", "{}");

        Check("hotter", Make(good.Replace("cpu", "hotter")).Read(50, 70) == 70 && Make(good.Replace("cpu", "hotter")).Read(null, 70) == 70);

        var f = new FanPlan { Curve = c }; f.Use(null, true);
        Check("starts on curve", f.Step(50, 40) == 40);
        int? one = f.Step(80, 40); Check("a one-second spike is eased", one > 40 && one <= 48);
        int last = one.Value; bool rising = true;
        for (int i = 0; i < 25; i++) { int v = f.Step(80, 40).Value; rising &= v >= last && v - last <= 9; last = v; }
        Check("reaches the target smoothly", rising && last >= 99);
        for (int i = 0; i < 5; i++) last = f.Step(78, 40).Value;
        Check("ignores a 2 degree dip", last >= 99);
        int before = last; last = f.Step(40, 40).Value; Check("falls gently", before - last <= 3);
        for (int i = 0; i < 80; i++) last = f.Step(40, 40).Value;
        Check("settles low", last <= 34);
        Check("no reading means automatic", f.Step(null, 40) == null);
        f.Use(60, false); Check("manual", f.Step(90, 90) == 60 && f.Mode == "manual");
        f.Use(null, false); Check("auto", f.Step(90, 90) == null && f.Mode == "auto");

        var g = new Guard(); g.Look(60, 60); Check("normal", g.Apply(40) == 40 && g.Apply(null) == null);
        g.Look(95, 60); Check("hot CPU", g.TooHot && g.Apply(40) == 100 && g.Apply(null) == null);
        g.Look(88, 60); Check("stays on until cooler", g.Apply(40) == 100);
        g.Look(84, 60); Check("releases", g.Apply(40) == 40);
        g.Look(60, 87); Check("hot GPU", g.Apply(40) == 100); g.Look(60, 70); Check("GPU releases", g.Apply(40) == 40);
        g.Max = true; Check("max", g.Apply(null) == 100); 
        for (int i = 0; i < 16; i++) g.Look(null, 50); Check("blind hands back", g.Apply(40) == null);
        g.Look(50, 50); Check("sight returns", g.Apply(40) == 100);
        Console.WriteLine(passed + " passed, " + failed + " failed");
        return failed;
    }
}
