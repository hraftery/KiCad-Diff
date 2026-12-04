
var keysDown = {};

var pan_zoom_diff;
var pan_zoom_hash1;
var pan_zoom_hash2;

// Filled in on window.onload with {pan_zoom, image} per pane; see
// broadcast_pane_view().
var pane_views = [];


var FIT_MARGIN = 0.98;

// Shared by the three svg-pan-zoom configs and the pinch-zoom branch of
// install_wheel_input() below, so pinch zoom and the +/- buttons step by
// the same factor.
var ZOOM_SCALE_SENSITIVITY = 0.2;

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

// --- Three-pane view sync -------------------------------------------------
//
// The diff pane and the two side-by-side panes are kept on the same view.
// The shared state is the viewport centre in SVG millimetres plus the zoom
// relative to the pane's content fit. With equal pane aspect ratios (diff
// pane W x 600, side panes W/2 x 300) that pair transfers verbatim: the
// letterbox mapping differs between panes only by one uniform factor, so the
// same (centre, relative zoom) reproduces the exact framing everywhere.
//
// Raw zoom/pan values cannot be shared instead: svg-pan-zoom's zoom is
// relative to each pane's initial zoom and its pan is in screen pixels, so
// both depend on the pane's size.

function get_pane_view_state(pan_zoom_object, image)
{
    // The pane's current view as {x, y, zoom_rel}: the viewport centre in
    // viewBox millimetres and the zoom relative to the content fit.
    var href = get_image_href(image);
    var image_box = get_image_element_box(image);

    if (!href || !valid_rect(image_box)) {
        return Promise.resolve(null);
    }

    var url = new URL(href, window.location.href).href;

    return get_svg_view_box(url).then(function(view_box) {
        if (!view_box) {
            return null;
        }

        var mapped = map_aspect_to_image_rect(view_box.width / view_box.height, image_box);
        var sizes = pan_zoom_object.getSizes();
        var pan = pan_zoom_object.getPan();
        var zoom = sizes.realZoom;

        // screen = pan + zoom * image_box_coord, so the viewport centre in
        // image-box coordinates is:
        var centre_box_x = (sizes.width / 2 - pan.x) / zoom;
        var centre_box_y = (sizes.height / 2 - pan.y) / zoom;

        return {
            x: view_box.x + (centre_box_x - mapped.x) * view_box.width / mapped.width,
            y: view_box.y + (centre_box_y - mapped.y) * view_box.height / mapped.height,
            zoom_rel: zoom / Math.min(sizes.width / mapped.width, sizes.height / mapped.height)
        };
    });
}

function apply_pane_view_state(pan_zoom_object, image, state)
{
    // Show state ({x, y, zoom_rel} from get_pane_view_state) in this pane.
    var href = get_image_href(image);
    var image_box = get_image_element_box(image);

    if (!href || !valid_rect(image_box)) {
        return Promise.resolve(null);
    }

    var url = new URL(href, window.location.href).href;

    return get_svg_view_box(url).then(function(view_box) {
        if (!view_box) {
            return;
        }

        var mapped = map_aspect_to_image_rect(view_box.width / view_box.height, image_box);
        var sizes = pan_zoom_object.getSizes();

        var fit_zoom = Math.min(sizes.width / mapped.width, sizes.height / mapped.height);
        var target_zoom = state.zoom_rel * fit_zoom;

        // zoom() is relative to the initial zoom; convert the absolute target.
        var original_zoom = sizes.realZoom / pan_zoom_object.getZoom();
        pan_zoom_object.zoom(target_zoom / original_zoom);

        // zoom() may clamp; use the resulting scale so the centre is exact.
        var actual_zoom = pan_zoom_object.getSizes().realZoom;

        var centre_box_x = mapped.x + (state.x - view_box.x) * mapped.width / view_box.width;
        var centre_box_y = mapped.y + (state.y - view_box.y) * mapped.height / view_box.height;

        pan_zoom_object.pan({
            x: sizes.width / 2 - centre_box_x * actual_zoom,
            y: sizes.height / 2 - centre_box_y * actual_zoom
        });
    });
}

// Guard against echo: applying a state to the other panes fires their
// onZoom/onPan handlers, which would otherwise broadcast right back.
var pane_sync_in_progress = false;

function broadcast_pane_view(source_index)
{
    // pane_views is only assigned once every pane exists; a zoom/pan event
    // during pane construction (e.g. the side panes' center:true) has nothing
    // to sync with yet.
    if (pane_sync_in_progress || pane_views.length === 0) {
        return;
    }

    var source = pane_views[source_index];

    get_pane_view_state(source.pan_zoom, source.image).then(function(state) {
        if (!state) {
            return;
        }

        pane_sync_in_progress = true;

        var applied = [];

        for (var i = 0; i < pane_views.length; i++) {
            if (i !== source_index) {
                applied.push(apply_pane_view_state(pane_views[i].pan_zoom, pane_views[i].image, state));
            }
        }

        Promise.all(applied).then(function() {
            pane_sync_in_progress = false;
        });
    });
}

// --- Wheel input: trackpad scroll pans, mouse wheel and pinch zoom ---------
//
// Browsers do not say which device produced a wheel event, so the three
// gestures are told apart heuristically:
//
// - Trackpad pinch: wheel events with ctrlKey set (macOS and Windows).
// - Shift+scroll: an explicit zoom request; browsers may swap the vertical
//   wheel delta onto the horizontal axis when shift is held, so the dominant
//   axis is used.
// - Mouse wheel notch: an integer pixel delta of a full notch (>= 100 px in
//   Chrome on Windows and macOS); deltas reported in lines or pages
//   (deltaMode 1/2, Firefox) always come from a wheel.
// - Trackpad two-finger scroll and Magic Mouse swipe: small, often fractional
//   pixel deltas, horizontal motion, or a rapid stream whose delta changes
//   from one event to the next as the gesture accelerates and decelerates.
//
// A plain wheel event therefore pans when it looks like a continuous scroll
// (content follows the fingers 1:1) and zooms at the cursor when it looks
// like a notch or a pinch. A large integer on its own is not enough: trackpads
// and the Magic Mouse reach three-digit deltas during a fast flick, while a
// wheel notch is an isolated tick or a repeated quantized delta. So inside a
// running gesture a large integer only zooms when it repeats the previous
// notch size; a changing magnitude is a flick and pans. A wheel notch that
// arrives right after a pan is therefore swallowed rather than trapping the
// whole spin in pan mode. Both readings stay usable, and ctrl+wheel and
// shift+wheel always zoom.
//
// The zoom branch mirrors svg-pan-zoom 3.6.1's handleMouseWheel delta maths
// (the deltaMode=0 wheelDelta adjustment and the log/divider smoothing), so
// wheel and pinch zoom feel like the zoom they replace.

var WHEEL_NOTCH_MIN_PIXELS = 100;
var WHEEL_RAPID_STREAM_MS = 40;
var WHEEL_STICKY_PAN_MS = 100;

function wheel_delta_repeats_gesture(evt, gesture)
{
    return Math.abs(evt.deltaY) === Math.abs(gesture.delta_y);
}

function wheel_event_is_notch(evt, gesture)
{
    // Lines (1) and pages (2) only come from a mouse wheel.
    if (evt.deltaMode !== 0) {
        return true;
    }

    // Horizontal motion means a swipe (trackpad or Magic Mouse); a wheel
    // notch never scrolls sideways.
    if (evt.deltaX !== 0) {
        return false;
    }

    // A notch is an integer delta of at least WHEEL_NOTCH_MIN_PIXELS; a
    // continuous scroll is small, fractional, or both.
    if (!Number.isInteger(evt.deltaY)
        || Math.abs(evt.deltaY) < WHEEL_NOTCH_MIN_PIXELS) {
        return false;
    }

    var gap = Date.now() - gesture.time;

    // Continuous devices ramp through three-digit integer deltas during a
    // fast flick, changing the delta on every event. A wheel repeats the same
    // quantized delta for every notch, so only an exact repeat keeps a rapid
    // stream in zoom mode.
    if (gap < WHEEL_RAPID_STREAM_MS
        && !wheel_delta_repeats_gesture(evt, gesture)) {
        return false;
    }

    // The tail of a flick can arrive after a short pause. Keep panning a
    // little longer, but still let a repeated notch size zoom so one
    // swallowed notch cannot trap a whole wheel spin.
    if (gesture.mode === "pan" && gap < WHEEL_STICKY_PAN_MS
        && !wheel_delta_repeats_gesture(evt, gesture)) {
        return false;
    }

    return true;
}

function install_wheel_input(svg, pan_zoom_object)
{
    var last_zoom_time = Date.now();
    var wheel_gesture = {time: 0, mode: null, delta_y: 0};

    svg.addEventListener("wheel", function(evt) {
        evt.preventDefault();

        var zoom = evt.ctrlKey || evt.shiftKey
            || wheel_event_is_notch(evt, wheel_gesture);

        wheel_gesture.time = Date.now();
        wheel_gesture.mode = zoom ? "zoom" : "pan";
        wheel_gesture.delta_y = evt.deltaY;

        if (zoom) {
            // Trackpad pinch, shift+scroll or mouse wheel notch: zoom at the
            // cursor point. Shift+scroll may arrive on the horizontal axis,
            // so use whichever axis carries the motion.
            var time_delta = Date.now() - last_zoom_time;
            last_zoom_time = Date.now();

            var axis_delta = evt.deltaY !== 0 ? evt.deltaY : evt.deltaX;
            var wheel_delta = evt.deltaY !== 0 ? evt.wheelDelta : evt.wheelDeltaX;
            var delta = axis_delta || 1;
            var divider = 3 + Math.max(0, 30 - time_delta);

            if ("deltaMode" in evt && evt.deltaMode === 0 && wheel_delta) {
                delta = axis_delta === 0 ? 0 : Math.abs(wheel_delta) / axis_delta;
            }

            delta = (-0.3 < delta && delta < 0.3)
                ? delta
                : ((delta > 0 ? 1 : -1) * Math.log(Math.abs(delta) + 10)) / divider;

            var screen_ctm = svg.getScreenCTM();

            if (!screen_ctm) {
                return;
            }

            var point = svg.createSVGPoint();
            point.x = evt.clientX;
            point.y = evt.clientY;
            point = point.matrixTransform(screen_ctm.inverse());

            pan_zoom_object.zoomAtPointBy(
                Math.pow(1 + ZOOM_SCALE_SENSITIVITY, -1 * delta), point
            );
            return;
        }

        // Two-finger scroll: pan by the pixel deltas, so the content follows
        // the fingers 1:1. This branch only sees deltaMode 0: line/page
        // deltas are treated as mouse wheel notches above.
        pan_zoom_object.panBy({
            x: -evt.deltaX,
            y: -evt.deltaY
        });
    }, {passive: false});
}

// --- Region rail -----------------------------------------------------------
//
// A narrow fixed column on the left that labels the page's three regions
// (Visual, Side-by-side, Table) with one segment per region, sized
// proportionally to how much page height the region occupies, plus a thumb
// showing which part of the page is currently on screen — a scrollbar for
// the whole page. Clicking a segment smooth-scrolls to that region.
//
// triptych.css shows the rail from 540px viewports and hides it below,
// reserving body space symmetrically; the JS only relies on clientHeight
// being 0 while the rail is hidden. Regions are located once at build time;
// a region that does not exist (e.g. a hand-built stand-in page without
// diff tables) is left out and the remaining segments close over the page
// bottom.

var REGION_RAIL_REGIONS = [
    {id: "compo-container", label: "Visual"},
    {id: "sbs-container", label: "Side-by-side"},
    {selector: ".tabbed", label: "Table"}
];

var region_rail = null;

function region_rail_build()
{
    var rail = document.createElement("div");
    rail.className = "region-rail";
    rail.id = "region-rail";

    var segments = [];

    for (var i = 0; i < REGION_RAIL_REGIONS.length; i++) {
        var spec = REGION_RAIL_REGIONS[i];
        var region = spec.id
            ? document.getElementById(spec.id)
            : document.querySelector(spec.selector);

        if (!region) {
            continue;
        }

        var segment = document.createElement("button");
        segment.type = "button";
        segment.className = "region-rail-segment";
        segment.textContent = spec.label;
        segment.title = "Scroll to " + spec.label;
        segment.addEventListener("click", function(region_element) {
            return function() {
                window.scrollTo({
                    top: region_element.getBoundingClientRect().top + window.pageYOffset - 8,
                    behavior: "smooth"
                });
            };
        }(region));

        rail.appendChild(segment);
        segments.push({element: segment, region: region});
    }

    if (segments.length === 0) {
        return;
    }

    var thumb = document.createElement("div");
    thumb.className = "region-rail-thumb";
    rail.appendChild(thumb);

    document.body.appendChild(rail);

    region_rail = {rail: rail, thumb: thumb, segments: segments};

    window.addEventListener("scroll", region_rail_update, {passive: true});
    window.addEventListener("resize", region_rail_update);
    region_rail_update();
}

function region_rail_update()
{
    if (!region_rail) {
        return;
    }

    var rail_height = region_rail.rail.clientHeight;

    if (rail_height < 1) {
        return;
    }

    var page_height = document.documentElement.scrollHeight;
    var scroll_y = window.pageYOffset;
    var viewport_height = window.innerHeight;

    if (page_height < 1) {
        return;
    }

    // Segment boundaries in document coordinates: the page top opens the
    // first region, each following region starts where its element starts,
    // and the page bottom closes the last one. Gaps between elements belong
    // to the preceding region.
    var boundaries = [0];

    for (var i = 1; i < region_rail.segments.length; i++) {
        boundaries.push(
            region_rail.segments[i].region.getBoundingClientRect().top + window.pageYOffset
        );
    }

    boundaries.push(page_height);

    for (var i = 0; i < region_rail.segments.length; i++) {
        var start = Math.min(boundaries[i], boundaries[i + 1]) / page_height;
        var end = Math.max(boundaries[i], boundaries[i + 1]) / page_height;
        var element = region_rail.segments[i].element;

        element.style.top = (start * rail_height) + "px";
        element.style.height = (Math.max((end - start) * rail_height, 0)) + "px";
    }

    // The thumb mirrors the on-screen window: offset and height are the
    // scroll position and the viewport height as a fraction of the page,
    // clamped so it stays inside the rail (and at least visible) when the
    // page is barely taller than the viewport.
    var thumb_height = Math.min(
        Math.max(viewport_height / page_height * rail_height, 10),
        rail_height
    );
    var thumb_top = scroll_y / page_height * rail_height;

    thumb_top = Math.min(Math.max(thumb_top, 0), rail_height - thumb_height);

    region_rail.thumb.style.top = thumb_top + "px";
    region_rail.thumb.style.height = thumb_height + "px";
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
            // svg-pan-zoom's wheel handler zooms on every wheel event, which
            // breaks trackpad two-finger scroll; install_wheel_input()
            // replaces it.
            mouseWheelZoomEnabled: false,
            // Allow fitting the whole (cropped) content, which can be smaller
            // than the viewport.
            minZoom: 0.1,
            maxZoom: 20,
            zoomScaleSensitivity: ZOOM_SCALE_SENSITIVITY,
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
        diff_zoom_button.title = "No visible differences on this page";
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

    pan_zoom_diff.setOnZoom(function(level) { broadcast_pane_view(0); });
    pan_zoom_diff.setOnPan(function(point) { broadcast_pane_view(0); });

    // Plain wheel pans, trackpad pinch (ctrl+wheel) zooms; the listener sits
    // on the SVG itself so it sees events on the overlaid images too.
    install_wheel_input(document.getElementById('svg-compo-diff'), pan_zoom_diff);


    //==========================================================

    pan_zoom_hash1 = svgPanZoom(
        '#hash1_image', {
            zoomEnabled: true,
            center: true,
            // Same limits as the diff pane so a synced view is never clamped
            // on one side only.
            minZoom: 0.1,
            maxZoom: 20,
            controlIconsEnabled: false,
            zoomScaleSensitivity: ZOOM_SCALE_SENSITIVITY,
            // svg-pan-zoom's wheel handler zooms on every wheel event, which
            // breaks trackpad two-finger scroll; install_wheel_input()
            // replaces it.
            mouseWheelZoomEnabled: false,
            fit: false
        }
    );

    pan_zoom_hash1.setOnZoom(function(level) { broadcast_pane_view(1); });
    pan_zoom_hash1.setOnPan(function(point) { broadcast_pane_view(1); });

    // Listener on the outer SVG; wheel events on the inner panes' images
    // bubble up to it.
    install_wheel_input(document.getElementById('svg-img1-id'), pan_zoom_hash1);


    //==========================================================

    pan_zoom_hash2 = svgPanZoom(
        '#hash2_image', {
            zoomEnabled: true,
            center: true,
            minZoom: 0.1,
            maxZoom: 20,
            controlIconsEnabled: false,
            zoomScaleSensitivity: ZOOM_SCALE_SENSITIVITY,
            // svg-pan-zoom's wheel handler zooms on every wheel event, which
            // breaks trackpad two-finger scroll; install_wheel_input()
            // replaces it.
            mouseWheelZoomEnabled: false,
            fit: false
        }
    );

    pan_zoom_hash2.setOnZoom(function(level) { broadcast_pane_view(2); });
    pan_zoom_hash2.setOnPan(function(point) { broadcast_pane_view(2); });

    install_wheel_input(document.getElementById('svg-img2-id'), pan_zoom_hash2);


    //===========================

    // The three panes showing the same layer. Order matches the indices the
    // broadcast_pane_view() handlers above were registered with. The diff
    // pane's two overlaid images share a viewBox (align_directories), so
    // either one represents its content mapping.
    pane_views = [
        {pan_zoom: pan_zoom_diff, image: document.querySelector('#svg-compo-diff image')},
        {pan_zoom: pan_zoom_hash1, image: document.querySelector('#hash1_image image')},
        {pan_zoom: pan_zoom_hash2, image: document.querySelector('#hash2_image image')},
    ];

    document.getElementById('svg-compo-diff').style.visibility = "visible";
    document.getElementById('hash1_image').style.visibility = "visible";
    document.getElementById('hash2_image').style.visibility = "visible";

    // The region rail is independent of the pan/zoom state; build it now
    // that the page regions exist.
    region_rail_build();

    // Default every pane to fit its content (the SVGs are cropped to content
    // at plot time). The diff pane has no viewBox of its own, so fit() cannot
    // help; measure the layer images instead. The fit's zoom/pan broadcasts
    // the same view to the side panes through the sync handlers above.
    fit_to_content(pan_zoom_diff, document.querySelectorAll('#svg-compo-diff image'))
        .catch(function(error) {
            console.error("[kidiff fit] default fit failed", error);
        });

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
