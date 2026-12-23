import QtQuick

Canvas {
    antialiasing: true
    // Во время перетаскивания края окна не рисуем тысячи линий на каждом шаге.
    id: sky
    onWidthChanged: redraw.restart()
    onHeightChanged: redraw.restart()
    Timer {
        id: redraw
        interval: 90
        onTriggered: sky.requestPaint()
    }
    onPaint: {
        if (width < 1 || height < 1)
            return;
        const c = getContext('2d');
        c.reset();
        // Стабильное расположение звёзд и рельефа при перерисовке.
        let seed = 427;
        function rand() {
            seed = (seed * 16807) % 2147483647;
            return seed / 2147483647;
        }
        function line(points, col, weight) {
            c.beginPath();
            c.moveTo(points[0], points[1]);
            for (let i = 2; i < points.length; i += 2)
                c.lineTo(points[i], points[i + 1]);
            c.strokeStyle = col;
            c.lineWidth = weight || 1;
            c.stroke();
        }
        function finish(fill, stroke, lw) {
            if (fill) {
                c.fillStyle = fill;
                c.fill();
            }
            if (stroke) {
                c.lineWidth = lw || 2;
                c.strokeStyle = stroke;
                c.stroke();
            }
        }
        function poly(points, col, stroke, lw) {
            c.beginPath();
            c.moveTo(points[0], points[1]);
            for (let i = 2; i < points.length; i += 2)
                c.lineTo(points[i], points[i + 1]);
            c.closePath();
            finish(col, stroke, lw);
        }
        function disk(x, y, r, col, stroke, lw) {
            c.beginPath();
            c.arc(x, y, r, 0, Math.PI * 2);
            finish(col, stroke, lw);
        }
        function box(x, y, w, h, r, col, stroke, lw) {
            c.beginPath();
            c.roundedRect(x, y, w, h, r, r);
            finish(col, stroke, lw);
        }
        function star(x, y, r, col) {
            poly([x - r, y, x - r * .2, y - r * .2, x, y - r * 1.35, x + r * .2, y - r * .2, x + r, y, x + r * .2, y + r * .2, x, y + r * 1.35, x - r * .2, y + r * .2], col);
        }
        const w = width, h = height;
        const X = w * .737, Y = h * .374, R = Math.min(h * .147, w * .12);
        let g = c.createLinearGradient(0, 0, 0, h);
        [[0, '#0d1122'], [.26, '#242956'], [.5, '#786daf'], [.61, '#f9a59e'], [.63, '#8676b2'], [.82, '#252846'], [1, '#0d1122']].forEach(t => g.addColorStop(t[0], t[1]));
        box(0, 0, w, h, 0, g);
        let glow = c.createRadialGradient(X, Y, 0, X, Y, R * 2.7);
        glow.addColorStop(0, '#ffded3');
        glow.addColorStop(.4, '#80feaebf');
        glow.addColorStop(1, '#00ecadcf');
        box(0, 0, w, h, 0, glow);
        for (let i = 0; i < 680; i++) {
            let x = rand() * w, y = rand() * h * .55;
            c.globalAlpha = rand() * .65 + .12;
            disk(x, y, .23 + rand() * .9, '#ffffff');
            if (i % 75 === 0)
                star(x, y, 3, '#ffffff');
        }
        c.globalAlpha = 1;
        g = c.createLinearGradient(0, Y - R, 0, Y + R);
        g.addColorStop(0, '#fffaf1');
        g.addColorStop(1, '#ffd3c5');
        disk(X, Y, R, g);
        for (let i = 0; i < 24; i++) {
            let x = X + (rand() - .5) * R * 4, y = Y + (.2 + rand()) * R;
            poly([x, y, x + rand() * 120, y - 1, x + rand() * 220, y, x + 22, y + rand() * 3], '#55ffe0dc');
        }
        line([X - R * 1.9, Y - R * .76, X - R * 1.24, Y - R * 1.17], '#90fff6ee', 1.2);
        star(X - R * 1.9, Y - R * .76, 3, '#ffffff');
        for (let layer = 0; layer < 4; layer++) {
            let pts = [0, h * .633], noise = 0, clr = ['#8773a6', '#554f8a', '#373969', '#20284b'][layer];
            for (let x = 0; x <= w + 2; x += 2) {
                let t = x / w, d = Math.abs(t - .76);
                noise = noise * .962 + (rand() - .5) * .009;
                let y = h * (.515 + layer * .037 - Math.min(.25, d) * .51 + Math.sin(30 * t + layer * 7) * .033 + Math.sin(83 * t + layer) * .009 + noise);
                pts.push(x, Math.min(y, h * .631));
            }
            pts.push(w, .633 * h);
            poly(pts, clr);
        }
        for (let i = 0; i < 1150; i++) {
            let x = rand() * w, y = (.633 + .31 * rand()) * h;
            let l = rand() * 44;
            c.globalAlpha = .05 + rand() * .25;
            line([x, y, x + l, y], rand() > .5 ? '#b4a1ed' : '#181d3d', rand() * 2 + .3);
        }
        for (let i = 0; i < 230; i++) {
            let t = rand(), x = X + (rand() + rand() - 1) * (R * (1.15 - t * .5)), y = h * (.635 + .25 * t);
            c.globalAlpha = rand() * (1 - t) * .9;
            line([x, y, x + 3 + rand() * 41, y], '#ffd7bc', .5 + rand() * 1.8);
        }
        c.globalAlpha = 1;
        // Дальний берег и лес на переднем плане.
        function pine(x, y, s, ink) {
            box(x - s * .015, y - s, s * .03, s, 0, ink);
            for (let i = 0; i < 9; i++) {
                let z = i * s * .092, b = (.05 + i * .02) * s;
                poly([x, y - s + z, x - b * (.5 + rand() * .4), y - s + z + s * .21, x, y - s + z + s * .16, x + b * .67, y - s + z + s * .21], ink);
            }
        }
        for (let i = 0; i < 180; i++) {
            let t = rand(), x = w * (.78 + .22 * t), y = h * (.795 - .095 * t * t + .008 * rand());
            box(x, y, 22, h - y, 0, '#10162a');
            pine(x, y, (.04 + rand() * .31) * h * t * t, '#10162a');
        }
        let a = w * .855, b = h * .781;
        box(a, b - 21, 38, 26, 0, '#10162a');
        poly([a - 6, b - 21, a + 12, b - 39, a + 32, b - 39, a + 45, b - 21], '#10162a');
        for (let j = 0; j < 3; j++)
            box(a + 5 + j * 11, b - 16, 6, 9, 0, '#ffc78d');
        for (let j = 0; j < 22; j++)
            line([a + rand() * 38, b + 15 + j * 2, a + rand() * 31, b + 15 + j * 2], '#68f69573', 1);
        g = c.createLinearGradient(0, 0, w, 0);
        g.addColorStop(0, '#0d1122');
        g.addColorStop(.23, '#f50d1122');
        g.addColorStop(.55, '#770d1122');
        g.addColorStop(.72, '#000d1122');
        box(0, 0, w, h, 0, g);
        g = c.createLinearGradient(0, 0, 0, h);
        g.addColorStop(0, '#0d1122');
        g.addColorStop(.17, '#000d1122');
        g.addColorStop(.72, '#000d1122');
        g.addColorStop(.96, '#0d1122');
        box(0, 0, w, h, 0, g);
    }
}
