
struct Uniforms /* buffer 0 0 */ {
    extent: vec2u,
    center_low: vec2f,
    center_high: vec2f,
    zoom: f32,
    rotation: f32, // 0 to 1 = 0
    c: vec2f, // 0 to 1 = 0.8,0
    c2: vec2f,
    c3: vec2f,
    t: f32, // hard 0 to hard 1 = 0
    iterations: u32, // hard 0 to 500 = 100
    twist: f32, // -pi to pi = 0
    phi: f32, // 0 to tau = 0
    psi: f32, // 0 to 12 = 1
    eta: f32, // 0 to 12 = 1
    squoosh: vec2f, // 0 to 10 = 1,1
    escape_distance: f32, // 0 to 10 = 2
    origin_preimages: u32, // hard 0 to hard 1 = 0 $bool
    neighborhood_radius: f32, // 0 to 0.2 = 0.01 $depend(origin_preimages=true)
    rad_mode: u32, // hard 0 to hard 1 = 0 $bool
    radmax: f32, // 0 to 10 = 4
    radscale: f32, // 0 to 1 = 0.2
    returns: u32, // hard 0 to hard 1 = 0 $bool
    return_radius: f32, // hard 0 to 1 = 0.01
    mag_mode: u32, // hard 0 to hard 1 = 0 $bool
    mag_scale: f32 // hard 0 to 2 = 2.0
}

@group(0) @binding(0) var<uniform> uniforms: Uniforms;
@group(0) @binding(1) var output_texture: texture_storage_2d<rgba8unorm, write>;

$paste(core.wgsl);
$paste(complex.wgsl);
$paste(rng.wgsl);


// Everything invariant during the orbit is collected here.
// This also ensures that perturbation experiments use precisely
// the same parameterization as the main orbit.
struct MapParams {
    phi: f32,
    psi: f32,
    eta: f32,

    phi_hat: vec2f,

    // c = (1 - delta, c_imag), with delta = 1/n.
    delta: f32,
    c_imag: f32,

    // -c/2, computed without ever forming 1 - delta.
    half_ebb: vec2f,

    cos_twist: f32,
    sin_twist: f32,
    squoosh: vec2f,

    affine_identity: bool,
    base_cn: bool,
}


// Specialized base-map iteration:
//
// G(z) = z + (x / |z|^2) z
// c    = 1 - delta + i*c_imag
//
// Therefore:
//
// x' = x + delta - y^2 / (x^2 + y^2)
// y' = y + x*y / (x^2 + y^2) - c_imag
//
// In particular, when c_imag = 0, the real axis stays exactly real.
fn iterate_cn(z: vec2f, delta: f32, c_imag: f32) -> vec2f {
    let q = dot(z, z);

    if (q == 0.0) {
        // The map is mathematically singular here.
        //
        // Origin-preimage mode stops before calling this. Elsewhere, retain
        // the old polar shader's conventional theta(0) = 0 continuation:
        // G(0) = (1,0), hence G(0) - c = (delta, -c_imag).
        return vec2f(delta, -c_imag);
    }

    return vec2f(
        z.x + delta - (z.y * z.y) / q,
        z.y + (z.x * z.y) / q - c_imag
    );
}


// Improved version of the original general polar shift.
//
// For eta = 1:
//
// cos(theta - phi) = dot(z, phi_hat) / |z|.
//
// If additionally psi = 1, the complete shift is algebraic:
//
// G(z) = z + (dot(z, phi_hat) / dot(z,z)) * z.
fn projective_shift_improved(z: vec2f, p: MapParams) -> vec2f {
    let q = dot(z, z);

    if (q == 0.0) {
        // Explicit replacement for the previous angle-at-zero behavior.
        // This is only a computational continuation, not a value of the
        // mathematical map at its singularity.
        let new_mag = cos(p.eta * p.phi);
        return vec2f(new_mag, 0.0);
    }

    // Fully algebraic path. This works for arbitrary phi.
    if (p.eta == 1.0 && p.psi == 1.0) {
        let projection = dot(z, p.phi_hat);
        return z + (projection / q) * z;
    }

    let r = sqrt(q);
    let theta = complex_angle(z);

    var new_mag: f32;

    if (p.eta == 1.0) {
        // Avoid cos(theta - phi), though psi may still require theta.
        new_mag = r + dot(z, p.phi_hat) / r;
    } else {
        // Fully general fallback.
        new_mag = r + cos(p.eta * (theta - p.phi));
    }

    if (p.psi == 1.0) {
        // Preserve the input direction algebraically instead of reconstructing
        // it from cos(theta), sin(theta). Among other things, this prevents
        // trigonometric pi-roundoff from leaking off the real axis.
        return (new_mag / r) * z;
    }

    let output_theta = p.psi * theta;
    return new_mag * vec2f(cos(output_theta), sin(output_theta));
}


// Your original translation / squoosh / twist pipeline, now shared by
// both the main orbit and its perturbations.
fn apply_post_shift(g: vec2f, p: MapParams) -> vec2f {
    if (p.affine_identity) {
        // g - c, with c represented through delta.
        return g + 2.0 * p.half_ebb;
    }

    let mid = g + p.half_ebb;
    let mids = vec2f(
        mid.x / p.squoosh.x,
        mid.y / p.squoosh.y
    );

    let rotated = vec2f(
        mids.x * p.cos_twist - mids.y * p.sin_twist,
        mids.x * p.sin_twist + mids.y * p.cos_twist
    );

    return rotated + p.half_ebb;
}


fn step_map(z: vec2f, p: MapParams) -> vec2f {
    // Highest-fidelity path for the exact base c_n family.
    if (p.base_cn) {
        return iterate_cn(z, p.delta, p.c_imag);
    }

    let shifted = projective_shift_improved(z, p);
    return apply_post_shift(shifted, p);
}


// Retained experimental helper.
fn iterate_polar_foo(
    x: vec2<f32>,
    phi: f32,
    psi: f32,
    eta: f32,
    c: vec2f,
    cosTwist: f32,
    sinTwist: f32,
    squoosh: vec2f
) -> vec2<f32> {
    let x_mag = complex_mag(x);
    let x_angle = complex_angle(x);
    let j = x_mag + c.x * sin(x_angle);
    let theta = x_angle + j;
    return vec2<f32>(j * cos(theta), j * sin(theta));
}


fn color_rb_phase(z: vec2<f32>, escape_threshold: f32) -> vec4<f32> {
    let m = complex_mag(z);
    let a = complex_angle(z);

    let scaled_mag   = pow(m / escape_threshold, 0.5);
    let scaled_angle = (a + 3.1415926535) / 6.283185307179586;

    let r = max(0.0, 2.0 * scaled_angle - 1.0);
    let b = max(0.0, 2.0 * (1.0 - scaled_angle) - 1.0);
    let g = scaled_mag;

    return vec4<f32>(r, g, b, 1.0);
}


fn hsv_to_rgb(h: f32, s: f32, v: f32) -> vec3<f32> {
    let c = v * s;
    let hp = fract(h) * 6.0;
    let x = c * (1.0 - abs(fract(hp / 2.0) * 2.0 - 1.0));
    let m = v - c;

    var rgb: vec3<f32>;

    if (hp < 1.0)      { rgb = vec3<f32>(c, x, 0.0); }
    else if (hp < 2.0) { rgb = vec3<f32>(x, c, 0.0); }
    else if (hp < 3.0) { rgb = vec3<f32>(0.0, c, x); }
    else if (hp < 4.0) { rgb = vec3<f32>(0.0, x, c); }
    else if (hp < 5.0) { rgb = vec3<f32>(x, 0.0, c); }
    else               { rgb = vec3<f32>(c, 0.0, x); }

    return rgb + vec3<f32>(m);
}


fn color_checkerboard(z: vec2<f32>, scale: f32) -> vec4<f32> {
    let a = complex_angle(z);
    let hue = (a + 3.1415926535) / 6.283185307179586;

    let cx = floor(z.x * scale);
    let cy = floor(z.y * scale);

    let checker = (cx + cy) - 2.0 * floor((cx + cy) * 0.5);
    let v = 0.5 + 0.4 * checker;

    let rgb = hsv_to_rgb(hue, 0.8, v);
    return vec4<f32>(rgb, 1.0);
}


fn color_poles_zeros(z: vec2<f32>, escape_threshold: f32) -> vec4<f32> {
    let m = complex_mag(z);
    let a = complex_angle(z);

    let lm = clamp(
        log(m + 1e-6) / log(escape_threshold + 1.0),
        -1.0,
        1.0
    );
    let gray = 0.5 + 0.5 * lm;

    let hue = (a + 3.1415926535) / 6.283185307179586;
    let tint = hsv_to_rgb(hue, 0.35, 1.0);

    return vec4<f32>(gray * tint, 1.0);
}


fn color_phase_with_contours(
    z: vec2<f32>,
    escape_threshold: f32
) -> vec4<f32> {
    let m = complex_mag(z);
    let a = complex_angle(z);

    let hue = (a + 3.1415926535) / 6.283185307179586;

    let log_m = log2(m + 1e-6);
    let frac  = fract(log_m);
    let band  = smoothstep(0.0, 0.08, frac)
              * smoothstep(1.0, 0.92, frac);

    let lightness = 0.5 + 0.4
        * (log_m / log2(escape_threshold + 1.0));

    let rgb = hsv_to_rgb(
        hue,
        1.0,
        clamp(lightness, 0.0, 1.0) * band
    );

    return vec4<f32>(rgb, 1.0);
}


@compute @workgroup_size(16, 16)
fn main(@builtin(global_invocation_id) id: vec3<u32>) {
    let px = id.x;
    let py = id.y;

    if (px >= uniforms.extent.x || py >= uniforms.extent.y) {
        return;
    }

    var z = ${pixel_mapping}(
        id.xy,
        uniforms.center_low,
        uniforms.center_high,
        uniforms.extent,
        uniforms.rotation,
        uniforms.zoom
    );

    let orig_z = z;
    let orig_mag_sq = dot(orig_z, orig_z);

    let escape_threshold =
        uniforms.escape_distance * uniforms.escape_distance;

    // Preserve the existing parameter convention:
    // uniforms.c.x = n and Re(c) = 1 - 1/n.
    let delta = 1.0 - uniforms.c.x;
    let c_imag = uniforms.c.y;

    let affine_identity =
        uniforms.twist == 0.0 &&
        uniforms.squoosh.x == 1.0 &&
        uniforms.squoosh.y == 1.0;

    var params: MapParams;

    params.phi = uniforms.phi;
    params.psi = uniforms.psi;
    params.eta = uniforms.eta;
    params.phi_hat = vec2f(cos(uniforms.phi), sin(uniforms.phi));

    params.delta = delta;
    params.c_imag = c_imag;

    // -c/2 = ((delta - 1)/2, -c_imag/2)
    params.half_ebb = vec2f(
        0.5 * (delta - 1.0),
        -0.5 * c_imag
    );

    params.cos_twist = cos(uniforms.twist);
    params.sin_twist = sin(uniforms.twist);
    params.squoosh = uniforms.squoosh;
    params.affine_identity = affine_identity;

    // Conditions under which iterate_cn is the complete step, including
    // translation and post-processing.
    params.base_cn =
        affine_identity &&
        uniforms.phi == 0.0 &&
        uniforms.psi == 1.0 &&
        uniforms.eta == 1.0;

    var escaped = false;
    var escape_iter = uniforms.iterations;

    var died = false;

    // These retain the original shader's squared-radius convention.
    var minrad = 100000.0;
    var maxrad = 0.0;

    var iter = 0u;
    var cavg = 0.0;

    let perturb_epsilon = 1.19e-6;
    let n_perturbations = 1u;

    let transient_skip =
        u32(f32(uniforms.iterations) * 0.95);

    let rad_sq =
        uniforms.neighborhood_radius * uniforms.neighborhood_radius;

    let ret_rad_sq =
        uniforms.return_radius * uniforms.return_radius;

    var return_time = uniforms.iterations;
    var mag_sum = 0.0;

    for (
        iter = 0u;
        iter < uniforms.iterations;
        iter = iter + 1u
    ) {
        let mag_sq = dot(z, z);

        if (!escaped && mag_sq > escape_threshold) {
            escaped = true;
            escape_iter = iter;
        }

        // An exact origin counts as a preimage hit even if the requested
        // neighborhood radius is zero.
        if (mag_sq == 0.0 || mag_sq < rad_sq) {
            died = true;

            if (uniforms.origin_preimages == 1u) {
                // The binary classification is already decided. Do not choose
                // an arbitrary outgoing direction at the singularity.
                break;
            }
        }

        minrad = min(minrad, mag_sq);
        maxrad = max(maxrad, mag_sq);

        let f_z = step_map(z, params);

        // Finite-window local-expansion diagnostic.
        //
        // This now measures
        //
        // |F(z + epsilon*u) - F(z)| / epsilon
        //
        // using exactly the same effective parameters and post-processing
        // as the main orbit.
        if (iter >= transient_skip) {
            var growth_sum = 0.0;

            for (
                var p = 0u;
                p < n_perturbations;
                p = p + 1u
            ) {
                let rng_seed =
                    pcg_hash(px + pcg_hash(py << 1)) ^ pcg_hash(p);

                let random_angle =
                    random_float(rng_seed) * 6.283185307;

                let perturb_direction = vec2f(
                    cos(random_angle),
                    sin(random_angle)
                );

                let z_pert =
                    z + perturb_direction * perturb_epsilon;

                let f_pert = step_map(z_pert, params);

                let growth =
                    length(f_pert - f_z) / perturb_epsilon;

                growth_sum += growth;
            }

            let avg_growth =
                growth_sum / f32(n_perturbations);

            cavg = c_avg(
                cavg,
                log(max(avg_growth, 1e-30)),
                iter + 1u - transient_skip
            );
        }

        mag_sum += length(f_z - z);
        z = f_z;

        if (return_time == uniforms.iterations) {
            let return_delta = z - orig_z;

            if (dot(return_delta, return_delta) < ret_rad_sq) {
                // iter + 1 is the actual number of map applications.
                return_time = iter + 1u;
            }
        }
    }

    var color: vec4<f32>;

    if (uniforms.origin_preimages == 1u) {
        if (died) {
            color = vec4<f32>(0.0, 1.0, 1.0, 1.0);
        } else {
            color = vec4<f32>(0.0, 0.0, 0.0, 1.0);
        }
    } else if (uniforms.rad_mode == 1u) {
        let rad_res =
            uniforms.radscale * (maxrad - minrad)
            / max(orig_mag_sq, 1e-30);

        color = vec4<f32>(
            rad_res,
            0.0,
            uniforms.radmax - rad_res,
            1.0
        );
    } else if (uniforms.returns == 1u) {
        let denominator =
            f32(max(uniforms.iterations, 1u));

        let scaled = f32(return_time) / denominator;
        color = vec4<f32>(scaled, scaled, scaled, 1.0);
    } else if (uniforms.mag_mode == 1u) {
        let denominator =
            f32(max(uniforms.iterations, 1u)) * uniforms.mag_scale;

        let scaled = mag_sum / denominator;
        color = vec4<f32>(scaled, scaled, scaled, 1.0);
    } else if (escaped) {
        let denominator =
            f32(max(uniforms.iterations, 1u));

        let escape_speed =
            1.0 - pow(f32(escape_iter) / denominator, 2.0);

        color = vec4<f32>(
            escape_speed,
            escape_speed,
            escape_speed,
            1.0
        );
    } else {
        color = color_checkerboard(z, 10.0);

        // Alternative retained coloring modes:
        // color = color_poles_zeros(z, escape_threshold);
        // color = color_phase_with_contours(z, escape_threshold);
    }

    // Local-expansion visualization, if desired:
    // color = vec4<f32>(
    //     1.0 - cavg / 10.0,
    //     1.0 + cavg / 5.0,
    //     1.0 + cavg / 5.0,
    //     1.0
    // );

    textureStore(
        output_texture,
        vec2<i32>(i32(px), i32(py)),
        color
    );
}
