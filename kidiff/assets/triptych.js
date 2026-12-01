
var keysDown = {};

var pan_zoom_diff;
var pan_zoom_hash1;
var pan_zoom_hash2;


var FIT_MARGIN = 0.98;

function valid_rect(rect)
{
    return rect
        && isFinite(rect.x)
        && isFinite(rect.y)
        && isFinite(rect.width)
        && isFinite(rect.height)
        && rect.width > 0
        && rect.height > 0;
}

// Like valid_rect, but a zero width or height is allowed. Diff bounding boxes
// collapse to a line when every changed primitive shares one coordinate (e.g.
// a wire that only got longer along x), and those still need to be unioned
// rather than silently dropped.
function valid_rect_extent(rect)
{
    return rect
        && isFinite(rect.x)
        && isFinite(rect.y)
        && isFinite(rect.width)
        && isFinite(rect.height)
        && rect.width >= 0
        && rect.height >= 0;
}

function rect_union(a, b)
{
    if (!valid_rect_extent(a)) {
        return b;
    }

    if (!valid_rect_extent(b)) {
        return a;
    }

    var x1 = Math.min(a.x, b.x);
    var y1 = Math.min(a.y, b.y);
    var x2 = Math.max(a.x + a.width, b.x + b.width);
    var y2 = Math.max(a.y + a.height, b.y + b.height);

    return {x: x1, y: y1, width: x2 - x1, height: y2 - y1};
}


function get_image_href(image)
{
    var href = image.getAttribute("href");

    if (!href) {
        href = image.getAttributeNS("http://www.w3.org/1999/xlink", "href");
    }

    return href;
}

function get_image_element_box(image)
{
    var box = null;

    try {
        box = image.getBBox();
    } catch (error) {
        box = null;
    }

    if (valid_rect(box)) {
        return {x: box.x, y: box.y, width: box.width, height: box.height};
    }

    return null;
}

var svg_view_box_cache = {};

function get_svg_view_box(url)
{
    // Read just the root viewBox. The frontend only needs the aspect ratio, so
    // the millimetre width/height are returned as-is.
    if (url in svg_view_box_cache) {
        return Promise.resolve(svg_view_box_cache[url]);
    }

    return fetch(url, {credentials: "same-origin"})
        .then(function(response) {
            if (!response.ok) {
                throw new Error("HTTP " + response.status + " for " + url);
            }

            return response.text();
        })
        .then(function(text) {
            var box_match = /<svg\b[^>]*?\bviewBox="\s*([-\d.eE+]+)[\s,]+([-\d.eE+]+)[\s,]+([-\d.eE+]+)[\s,]+([-\d.eE+]+)/.exec(text);

            var x = box_match ? parseFloat(box_match[1]) : NaN;
            var y = box_match ? parseFloat(box_match[2]) : NaN;
            var width = box_match ? parseFloat(box_match[3]) : NaN;
            var height = box_match ? parseFloat(box_match[4]) : NaN;

            if (!(width > 0 && height > 0) || !isFinite(x) || !isFinite(y)) {
                svg_view_box_cache[url] = null;
                return null;
            }

            svg_view_box_cache[url] = {
                x: x,
                y: y,
                width: width,
                height: height
            };

            return svg_view_box_cache[url];
        });
}

function get_svg_aspect_ratio(url)
{
    // The SVGs are cropped to their content at plot time, so their own aspect
    // ratio is the content aspect ratio.
    return get_svg_view_box(url).then(function(view_box) {
        if (!view_box) {
            return null;
        }

        return view_box.width / view_box.height;
    });
}

function map_aspect_to_image_rect(aspect_ratio, image_box)
{
    // The <image> element uses preserveAspectRatio="xMidYMid meet": the drawing
    // is scaled to fit the element box and centred, leaving letterbox bars.
    var width = image_box.width;
    var height = width / aspect_ratio;

    if (height > image_box.height) {
        height = image_box.height;
        width = height * aspect_ratio;
    }

    return {
        x: image_box.x + (image_box.width - width) / 2,
        y: image_box.y + (image_box.height - height) / 2,
        width: width,
        height: height
    };
}

function get_image_content_bounds(image)
{
    var href = get_image_href(image);
    var image_box = get_image_element_box(image);

    if (!href || !valid_rect(image_box)) {
        return Promise.resolve(null);
    }

    var url = new URL(href, window.location.href).href;

    return get_svg_aspect_ratio(url).then(function(aspect_ratio) {
        if (!aspect_ratio) {
            // No viewBox to read; fall back to the element box.
            return image_box;
        }

        return map_aspect_to_image_rect(aspect_ratio, image_box);
    });
}

function get_images_content_bounds(images)
{
    var promises = [];

    for (var i = 0; i < images.length; i++) {
        promises.push(
            get_image_content_bounds(images[i]).catch(function(error) {
                console.warn("[kidiff fit] could not measure image", error);
                return null;
            })
        );
    }

    return Promise.all(promises).then(function(bounds_list) {
        var bounds = null;

        for (var i = 0; i < bounds_list.length; i++) {
            bounds = rect_union(bounds, bounds_list[i]);
        }

        return bounds;
    });
}

function fit_to_content(pan_zoom_object, images)
{
    // Fit the largest scale that shows all the drawn content, centred.
    return get_images_content_bounds(images).then(function(content_bounds) {
        if (!valid_rect(content_bounds)) {
            console.warn("[kidiff fit] content bounds unavailable, falling back to fit()");
            pan_zoom_object.fit();
            pan_zoom_object.center();
            return;
        }

        var sizes = pan_zoom_object.getSizes();
        var viewport_width = sizes.width;
        var viewport_height = sizes.height;

        var scale = Math.min(
            viewport_width / content_bounds.width,
            viewport_height / content_bounds.height
        ) * FIT_MARGIN;

        var current_absolute_zoom = sizes.realZoom;
        var current_relative_zoom = pan_zoom_object.getZoom();
        var original_zoom = current_absolute_zoom / current_relative_zoom;
        var relative_zoom = scale / original_zoom;

        pan_zoom_object.zoom(relative_zoom);

        // zoom() may clamp the requested level. Use the resulting scale so the
        // content is still centred correctly.
        var actual_scale = pan_zoom_object.getSizes().realZoom;
        var pan_x = (viewport_width - content_bounds.width * actual_scale) / 2
            - content_bounds.x * actual_scale;
        var pan_y = (viewport_height - content_bounds.height * actual_scale) / 2
            - content_bounds.y * actual_scale;

        pan_zoom_object.pan({x: pan_x, y: pan_y});
    });
}

// Pad a target rect so the fit does not pinch the diff to the very edge of
// the viewport. Pixels in image-box coordinates (where the SVG <image> draws
// its letterboxed content), so the padding stays meaningful even when the
// bbox itself collapses to a line.
var DIFF_FIT_PADDING = 10;

function fit_to_diff_bbox(pan_zoom_object, images)
{
    if (!diff_bbox) {
        // The button is supposed to be disabled when there is no positional
        // diff, so a click reaching here would only mean someone called the
        // function directly. Bail out instead of silently doing something
        // else (a fit-to-content fallback would be misleading: this button
        // promises a zoom to the diff, not a zoom to the page).
        console.warn("[kidiff fit] no diff bounding box; ignoring click");
        return Promise.resolve();
    }

    // diff_bbox is in millimetres, the same units as the SVG viewBox. The
    // <image> element letterboxes its viewBox into its image box; map into
    // image-box coordinates so the fit lands where the user actually sees
    // the change. With two overlaid images we union the two rects.
    var promises = [];

    for (var i = 0; i < images.length; i++) {
        promises.push(
            _diff_bbox_in_image_coords(images[i]).catch(function(error) {
                console.warn("[kidiff fit] could not measure image", error);
                return null;
            })
        );
    }

    // Promise is returned so callers can await the fit (and so their
    // ``.catch(...)`` has something to attach to).
    return Promise.all(promises).then(function(bounds_list) {
        var bounds = null;

        for (var i = 0; i < bounds_list.length; i++) {
            bounds = rect_union(bounds, bounds_list[i]);
        }

        if (!bounds) {
            console.warn("[kidiff fit] no image bounds available, falling back to fit()");
            pan_zoom_object.fit();
            pan_zoom_object.center();
            return;
        }

        // Apply padding before validating: a degenerate bbox (e.g. a horizontal
        // line that collapses to height=0) is still meaningful to fit on, and
        // the padding gives it a non-zero extent so the rest of the math works.
        var padded = {
            x: bounds.x - DIFF_FIT_PADDING,
            y: bounds.y - DIFF_FIT_PADDING,
            width: bounds.width + 2 * DIFF_FIT_PADDING,
            height: bounds.height + 2 * DIFF_FIT_PADDING,
        };

        if (!valid_rect(padded)) {
            console.warn("[kidiff fit] diff bbox could not be mapped, falling back to fit()");
            pan_zoom_object.fit();
            pan_zoom_object.center();
            return;
        }

        var sizes = pan_zoom_object.getSizes();
        var viewport_width = sizes.width;
        var viewport_height = sizes.height;

        var scale = Math.min(
            viewport_width / padded.width,
            viewport_height / padded.height
        ) * FIT_MARGIN;

        var current_absolute_zoom = sizes.realZoom;
        var current_relative_zoom = pan_zoom_object.getZoom();
        var original_zoom = current_absolute_zoom / current_relative_zoom;
        var relative_zoom = scale / original_zoom;

        pan_zoom_object.zoom(relative_zoom);

        var actual_scale = pan_zoom_object.getSizes().realZoom;
        var pan_x = (viewport_width - padded.width * actual_scale) / 2
            - padded.x * actual_scale;
        var pan_y = (viewport_height - padded.height * actual_scale) / 2
            - padded.y * actual_scale;

        pan_zoom_object.pan({x: pan_x, y: pan_y});
    });
}

function _diff_bbox_in_image_coords(image)
{
    // diff_bbox lives in the SVG's user units (mm for cropped PCB and
    // schematic SVGs alike). Convert it to image-box pixels using the same
    // aspect-ratio mapping get_image_content_bounds uses, so the fit lands
    // where the user actually sees the change rather than on an empty part
    // of the letterbox.
    var href = get_image_href(image);
    var image_box = get_image_element_box(image);

    if (!href || !valid_rect(image_box)) {
        return Promise.resolve(null);
    }

    var url = new URL(href, window.location.href).href;

    return get_svg_view_box(url).then(function(view_box) {
        if (!view_box) {
            return image_box;
        }

        var mapped = map_aspect_to_image_rect(view_box.width / view_box.height, image_box);
        var scale_x = mapped.width / view_box.width;
        var scale_y = mapped.height / view_box.height;

        return {
            x: mapped.x + (diff_bbox.x - view_box.x) * scale_x,
            y: mapped.y + (diff_bbox.y - view_box.y) * scale_y,
            width: diff_bbox.width * scale_x,
            height: diff_bbox.height * scale_y,
        };
    });
}

function setCookie(cname, cvalue, exdays)
{
    const d = new Date();
    d.setTime(d.getTime() + (exdays * 24 * 60 * 60 * 1000));
    var expires = "expires=" + d.toUTCString();
    document.cookie = cname + "=" + cvalue + ";" + expires + ";path=/";
}

function getCookie(cname)
{
    name = cname + "=";
    decodedCookie = decodeURIComponent(document.cookie);
    ca = decodedCookie.split(';');
    for (i = 0; i < ca.length; i++)
    {
        c = ca[i];
        while (c.charAt(0) == ' ') {
            {
                c = c.substring(1);
            }
        }
        if (c.indexOf(name) == 0) {
            {
                return c.substring(name.length, c.length);
            }
        }
    }
    return "";
}

function save_svg_pan_zoom_settings(pan_zoom_oject, cname_base)
{
    panx   = pan_zoom_oject.getPan().x;
    pany   = pan_zoom_oject.getPan().y;
    width  = pan_zoom_oject.getSizes().width;
    height = pan_zoom_oject.getSizes().height;
    zoom   = pan_zoom_oject.getSizes().realZoom;

    setCookie(cname_base + "_panx",   panx,   1);
    setCookie(cname_base + "_pany",   pany,   1);
    setCookie(cname_base + "_width",  width,  1);
    setCookie(cname_base + "_height", height, 1);
    setCookie(cname_base + "_zoom",   zoom,   1);

    return {panx, pany, width, height, zoom}
}

function retrieve_svg_pan_zoom_settings(pan_zoom_oject, cname_base)
{
    panx   = getCookie(cname_base + "_panx");
    pany   = getCookie(cname_base + "_pany");
    width  = getCookie(cname_base + "_width");
    height = getCookie(cname_base + "_height");
    zoom   = getCookie(cname_base + "_zoom");

    // No saved view: leave the current state alone and report that nothing was
    // restored, so the caller can fit to content instead.
    if (!panx || !pany || !zoom) {
        return false;
    }

    pan_zoom_oject.zoom(parseFloat(zoom));
    pan_zoom_oject.pan({x: parseFloat(panx), y: parseFloat(pany)});

    return true;
}

window.onkeydown = function(e)
{
    keysDown[e.key] = true;

    if (keysDown.ArrowLeft)
    {
        keysDown = {};
        document.location.href = previous_page; // this variable is in the html
    }

    if (keysDown.ArrowRight)
    {
        keysDown = {};
        document.location.href = next_page; // this variable is in the html
    }

    if (keysDown.h || keysDown.H || e.which === 32) {
        keysDown = {};
        document.location.href = homepage;
    }

    if (keysDown.f || keysDown.F) {
        keysDown = {};
        pan_zoom_diff.resetZoom();
        pan_zoom_diff.center();
        pan_zoom_hash1.resetZoom();
        pan_zoom_hash1.center();
        pan_zoom_hash2.resetZoom();
        pan_zoom_hash2.center();
    }

    if (keysDown.ArrowUp || event.key === ']')
    {
        keysDown = {};

        tabs = $("input:radio[name='tabbed']");
        selected_tab = tabs.index(tabs.filter(':checked'));

        new_index = selected_tab + 1;
        if (new_index >= tabs.length) {
            new_index = 0;
        }

        tabs[new_index].checked = true;
    }

    if (keysDown.ArrowDown || event.key === '[')
    {
        keysDown = {};

        tabs = $("input:radio[name='tabbed']");
        selected_tab = tabs.index(tabs.filter(':checked'));

        new_index = selected_tab - 1;
        if (new_index < 0) {
            new_index = tabs.length-1;
        }

        tabs[new_index].checked = true;
    }

};

window.onload = function()
{
    document.getElementById('svg-compo-diff').style.visibility = "hidden";
    document.getElementById('hash1_image').style.visibility = "hidden";
    document.getElementById('hash2_image').style.visibility = "hidden";

    pan_zoom_diff = svgPanZoom(
        '#svg-compo-diff', {
            zoomEnabled: true,
            controlIconsEnabled: false,
            //center: true,
            // Allow fitting the whole (cropped) content, which can be smaller
            // than the viewport.
            minZoom: 0.1,
            maxZoom: 20,
            zoomScaleSensitivity: 0.1,
            fit: false,
            viewportSelector: '.svg-pan-zoom_diff-viewport',
            eventsListenerElement: document.querySelector('#svg-compo-diff .svg-pan-zoom_diff-viewport')
        }
    );

    document.getElementById('diff-zoom-in').addEventListener(
        'click', function(ev) {
            ev.preventDefault();
            pan_zoom_diff.zoomIn();
        }
    );

    document.getElementById('diff-zoom-out').addEventListener(
        'click', function(ev) {
            ev.preventDefault();
            pan_zoom_diff.zoomOut();
        }
    );

    document.getElementById('diff-fit').addEventListener(
        'click', function(ev) {
            ev.preventDefault();

            var images = document.querySelectorAll('#svg-compo-diff image');

            fit_to_content(pan_zoom_diff, images).catch(function(error) {
                console.error("[kidiff fit] failed", error);
            });
        }
    );

    // The "Zoom to differences" button has nothing to aim at when the page
    // has no positional diff (e.g. identical source files, or a schematic
    // page whose sheet could not be resolved). Disable it so the button
    // visibly says "no diff" instead of silently doing something else.
    var diff_zoom_button = document.getElementById('diff-zoom-differences');
    if (!diff_bbox) {
        diff_zoom_button.disabled = true;
        diff_zoom_button.title = "No positional differences on this page";
    }

    document.getElementById('diff-zoom-differences').addEventListener(
        'click', function(ev) {
            ev.preventDefault();
            var images = document.querySelectorAll('#svg-compo-diff image');
            fit_to_diff_bbox(pan_zoom_diff, images).catch(function(error) {
                console.error("[kidiff fit] failed", error);
            });
        }
    );

    var diff_saved = retrieve_svg_pan_zoom_settings(pan_zoom_diff, "pan_zoom_diff");

    pan_zoom_diff.setOnZoom(function(level)
    {
        save_svg_pan_zoom_settings(pan_zoom_diff, "pan_zoom_diff");
    });

    pan_zoom_diff.setOnPan(function(point){
        save_svg_pan_zoom_settings(pan_zoom_diff, "pan_zoom_diff");
    });


    //==========================================================

    pan_zoom_hash1 = svgPanZoom(
        '#hash1_image', {
            zoomEnabled: true,
            center: true,
            minZoom: 1.0,
            maxZoom: 20,
            controlIconsEnabled: false,
            zoomScaleSensitivity: 0.1,
            fit: false
        }
    );

    document.getElementById('hash1-zoom-in').addEventListener(
        'click', function(ev) {
            ev.preventDefault();
            pan_zoom_hash1.zoomIn();
        }
    );

    document.getElementById('hash1-zoom-out').addEventListener(
        'click', function(ev) {
            ev.preventDefault();
            pan_zoom_hash1.zoomOut();
        }
    );

    document.getElementById('hash1-reset').addEventListener(
        'click', function(ev) {
            ev.preventDefault();
            pan_zoom_hash1.resetZoom();
        }
    );

    retrieve_svg_pan_zoom_settings(pan_zoom_hash1, "pan_zoom_hash1");

    pan_zoom_hash1.setOnZoom(function(level)
    {
        pan_zoom_hash2.zoom(level);
        pan_zoom_hash2.pan(pan_zoom_hash1.getPan());
        save_svg_pan_zoom_settings(pan_zoom_hash1, "pan_zoom_hash1");
    });

    pan_zoom_hash1.setOnPan(function(point)
    {
        pan_zoom_hash2.pan(point);
        save_svg_pan_zoom_settings(pan_zoom_hash1, "pan_zoom_hash1");
    });


    //==========================================================

    pan_zoom_hash2 = svgPanZoom(
        '#hash2_image', {
            zoomEnabled: true,
            center: true,
            minZoom: 1.0,
            maxZoom: 20,
            controlIconsEnabled: false,
            zoomScaleSensitivity: 0.1,
            fit: false
        }
    );

    document.getElementById('hash2-zoom-in').addEventListener(
        'click', function(ev) {
            ev.preventDefault();
            pan_zoom_hash2.zoomIn();
        }
    );

    document.getElementById('hash2-zoom-out').addEventListener(
        'click', function(ev) {
            ev.preventDefault();
            pan_zoom_hash2.zoomOut();
        }
    );

    document.getElementById('hash2-reset').addEventListener(
        'click', function(ev) {
            ev.preventDefault();
            pan_zoom_hash2.resetZoom();
        }
    );

    retrieve_svg_pan_zoom_settings(pan_zoom_hash2, "pan_zoom_hash2");

    pan_zoom_hash2.setOnZoom(function(level)
    {
        pan_zoom_hash1.zoom(level);
        pan_zoom_hash1.pan(pan_zoom_hash2.getPan());
        save_svg_pan_zoom_settings(pan_zoom_hash2, "pan_zoom_hash2");
    });

    pan_zoom_hash2.setOnPan(function(point)
    {
        pan_zoom_hash1.pan(point);
        save_svg_pan_zoom_settings(pan_zoom_hash2, "pan_zoom_hash2");
    });


    //===========================

    document.getElementById('svg-compo-diff').style.visibility = "visible";
    document.getElementById('hash1_image').style.visibility = "visible";
    document.getElementById('hash2_image').style.visibility = "visible";

    // Default every view to fit its content (the SVGs are cropped to content at
    // plot time). A saved pan/zoom cookie wins, so returning users keep their view.
    // The diff view has no viewBox of its own, so fit() cannot help; measure the
    // layer images instead.
    if (!diff_saved) {
        fit_to_content(pan_zoom_diff, document.querySelectorAll('#svg-compo-diff image'))
            .catch(function(error) {
                console.error("[kidiff fit] default fit failed", error);
            });
    }

    // The side-by-side panes have no viewBox of their own either, so there is
    // nothing to fit; their saved pan/zoom (restored above) is all they need.

};

// Hide fields with missing images
function imgError(image_id)
{
    // image.onerror = null;
    console.log("ID", image_id)
    document.getElementById(image_id).onerror = null;
    document.getElementById(image_id).style.display = "none";
    return true;
}
