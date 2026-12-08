package lan.steps.widget;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * New numbers from main-loop.sh (Termux), sent only when something changed:
 *   am broadcast -n lan.steps.widget/.Update -a lan.steps.widget.UPDATE -f 32 --es md walk --ei sit 0 --ei run 1
 *     --es lv 50,60,70,80 --ei td 6412 --ei h1 214 --ei lu 1796900000
 * md: mode (walk, watching, snoozed, quiet, away, paused, off, no-data); sit: seconds sitting at the Pi's answer;
 * run: 1 if they still count; lv: reminder levels in minutes; td: steps today; h1: steps in the last 60 min;
 * lu: when Light mode after a ride ends (Unix seconds, 0 = off).
 */
public class Update extends BroadcastReceiver {
    @Override
    public void onReceive(Context c, Intent i) {
        if (!"lan.steps.widget.UPDATE".equals(i.getAction())) return;
        String md = i.getStringExtra("md");
        if (md == null || md.length() > 16) return;
        String lv = i.getStringExtra("lv");
        c.getSharedPreferences("w", Context.MODE_PRIVATE).edit()
                .putString("md", md)
                .putInt("sit", Math.max(0, i.getIntExtra("sit", 0)))
                .putInt("run", i.getIntExtra("run", 1))
                .putString("lv", lv == null || lv.length() > 64 ? "50" : lv)
                .putInt("td", Math.max(0, i.getIntExtra("td", 0)))
                .putInt("h1", Math.max(0, i.getIntExtra("h1", 0)))
                .putLong("lu", Math.max(0, i.getIntExtra("lu", 0)))
                .putLong("at", System.currentTimeMillis())
                .apply();
        Widget.render(c);
        setResultCode(1);           // for a caller that waits (Termux's `am` does not)
    }
}
