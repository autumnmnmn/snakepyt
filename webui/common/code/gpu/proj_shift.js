
$css(`
    .proj-shift-container {
        display: flex;
        flex-direction: row;
    }

    .overlay {
        user-select: none;
        position: absolute;
        z-index: 1;
        top: 0;
        left: 0;
        pointer-events: none;
    }
`);

import { greek } from "/code/math/math.js";

import "/code/math/constants.js";
import { Vec2 as v2 } from "/code/math/vector.js";
import { Complex, cartesian as cart } from "/code/math/complex.js";
import { splitDouble } from "/code/math/precision.js";

import { translatedProjectiveShift } from "/code/math/proj_shift.js";

export async function main() {
    let canRender = false;
    let showTrajectory = false;

    let dirty = false;
    const concurrencyBuffer = new SharedArrayBuffer(4);
    const framesInFlight = new Int32Array(concurrencyBuffer);
    Atomics.store(framesInFlight, 0, 0);

    const maxFramesInFlight = 2;

    const observers = {};

    function computeTrajectory(startZ, maxIters, escapeThreshold) {
        const translation = cart(params.c_x, params.c_y);

        const trajectory = [startZ];
        let z = startZ;

        for (let i = 0; i < maxIters; i++) {
            if (z.magSq > escapeThreshold * escapeThreshold) {
                break;
            }
            z = translatedProjectiveShift(
                z,
                translation,
                params.phi,
                params.psi
            );
            trajectory.push(z.copy);
        }

        return trajectory;
    }

    const renderStack = $div("full");
    renderStack.dataset.name = "renderer";
    renderStack.style.position = "relative";

    const canvasModule = await $apply("gpu/canvas", renderStack);

    const canvas = canvasModule.canvas;
    const context = canvasModule.context;

    canvas.setAttribute("aria-label",
        "Interactive visualization of the iterated projective shift map.");
    canvas.setAttribute("role", "application");
    canvas.setAttribute("aria-keyshortcuts", "f");

    const compShader = await $gpu.loadShader("proj_shift", {
        "pixel_mapping" : "pixel_to_complex"
    });
    const blitShader = await $gpu.loadShader("blit_original");

    if (!compShader || !blitShader) return;

    const uniforms = compShader.bufferDefinitions["0,0"];
    const params = uniforms.vars;

    params.zoom = 1.0;
    //params.center_x = -(params.c_x / 2);
    //params.center_y = 0.0;

    var center_x = splitDouble(-(params.c_x / 2));
    var center_y = splitDouble(0.0);


    params.center_low_x = center_x[1];
    params.center_low_y = center_y[1];
    params.center_high_x = center_x[0];
    params.center_high_y = center_y[0];

    const controls = await $mod("control/panel",
        "Parameters", uniforms.getControlSettings(render)
    );

    const computePipeline = $gpu.device.createComputePipeline({
        layout: "auto",
        compute: {
            module: compShader.module,
            entryPoint: "main"
        }
    });

    const renderPipeline = $gpu.device.createRenderPipeline({
        layout: "auto",
        vertex: {
            module: blitShader.module,
            entryPoint: "vert"
        },
        fragment: {
            module: blitShader.module,
            entryPoint: "frag",
            targets: [ { format: $gpu.canvasFormat } ]
        },
        primitive: {
            topology: "triangle-list"
        }
    });

    const overlay = $svgElement("svg");
    overlay.classList = "full overlay";

    overlay.setAttribute("aria-label",
        "Overlay visualizing the trajectory \
         starting from the point under the cursor.")

    renderStack.appendChild(overlay);

    function showControls() {
        if (!topmost.isConnected) {
            topmost = renderStack;
        }
        else if (topmost.querySelector(".control-panel")) return;

        return ["show controls", async () => {
            const split = await $apply("layout/split",
                renderStack.parentNode,
                {
                    content: [controls.dom, renderStack],
                    percents: [20, 80]
                }
            );
            topmost = split.topmost;
        }];
    }

    function toggleTrajectory() {
        if (showTrajectory) return ["hide trajectory", () => {showTrajectory = false}];
        return ["show trajectory", () => {showTrajectory = true}];
    }

    function exitRenderer() {
        observers.resize?.disconnect();
        if (document.fullscreenElement) {
            document.exitFullscreen();
        }
        // relying on showControls' topmost check to have occurred before this can be called,
        // which is true bc that happens while the context menu is built.
        // this may not remain true if a hotkey is added for exiting w/o opening the menu
        const target = topmost.parentNode;
        target.replaceChildren();
        $apply("layout/nothing", target);
    }

    function saveFrame() {
        canvas.toBlob(blob => {
            const url = URL.createObjectURL(blob);
            const a = $element("a");
            a.href = url;
            a.download = `ps_web_${Date.now()}.png`;
            a.click();
            URL.revokeObjectURL(url);
        });
    }

    function saveTrajectory() {
        if (!showTrajectory) return;

        return ["save trajectory", () => {
            const svgString = new XMLSerializer().serializeToString(overlay);
            const blob = new Blob([svgString], { type: 'image/svg+xml' });
            const url = URL.createObjectURL(blob);
            const a = $element("a");
            a.href = url;
            a.download = `ps_traj_${Date.now()}.svg`;
            a.click();
            URL.revokeObjectURL(url);
        }];
    }

    renderStack.$preventCollapse = true;

    renderStack.addEventListener("keydown", (e) => {
        if (e.key === "f") {
            if (document.fullscreenElement) {
                document.exitFullscreen();
            }
            else {
                (topmost.isConnected ? topmost : renderStack).requestFullscreen();
            }
        }
    });

    const split = await $mod("layout/split",
        {
            content: [controls.dom, renderStack],
            percents: [20, 80]
        }
    );
    let topmost = split.topmost;

    const dpr = window.devicePixelRatio || 1;
    let width = canvas.clientWidth * dpr;
    let height = canvas.clientHeight * dpr;

    let outputTexture;
    let computeBindGroup;
    let renderBindGroup;

    const sampler = $gpu.device.createSampler({ magFilter: "nearest", minFilter: "nearest" });

    async function offscreenRender(scalingFactor) {
        const dims = v2.of(width * scalingFactor, height * scalingFactor);

        const texture = $gpu.device.createTexture({
            size: [dims.x, dims.y],
            format: "rgba8unorm",
            usage: GPUTextureUsage.STORAGE_BINDING | GPUTextureUsage.TEXTURE_BINDING,
        });

        const orig_height = params.extent_y;
        const orig_width = params.extent_x;

        params.extent_y *= scalingFactor;
        params.extent_x *= scalingFactor;

        computeBindGroup = $gpu.device.createBindGroup({
            layout: computePipeline.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: { buffer: uniforms.gpuBuffer } },
                { binding: 1, resource: texture.createView() }
            ]
        });

        renderBindGroup = $gpu.device.createBindGroup({
            layout: renderPipeline.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: sampler },
                { binding: 1, resource: texture.createView() }
            ]
        });

        const offscreen = $gpu.getOffscreenContext(dims);

        render(offscreen.context, dims);

        params.extent_y = orig_height;
        params.extent_x = orig_width;

        const blob = await offscreen.canvas.convertToBlob({ type: "image/png" });

        const url = URL.createObjectURL(blob);
        const a = $element("a");
        a.href = url;
        a.download = `ps_web_${Date.now()}.png`;
        a.click();
        URL.revokeObjectURL(url);
        texture.destroy();

        computeBindGroup = $gpu.device.createBindGroup({
            layout: computePipeline.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: { buffer: uniforms.gpuBuffer } },
                { binding: 1, resource: outputTexture.createView() }
            ]
        });

        renderBindGroup = $gpu.device.createBindGroup({
            layout: renderPipeline.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: sampler },
                { binding: 1, resource: outputTexture.createView() }
            ]
        });

    }

    function resize() {
        width = canvas.clientWidth * dpr;
        height = canvas.clientHeight * dpr;

        if (width * height === 0) {
            canRender = false;
            return;
        }

        overlay.setAttribute("viewBox", `0 0 ${width} ${height}`);
        overlay.setAttribute("width", width);
        overlay.setAttribute("height", height);

        canvas.width = width;
        canvas.height = height;

        const uniforms = compShader.bufferDefinitions["0,0"];

        params.extent_x = width;
        params.extent_y = height;

        canRender = true;

        outputTexture?.destroy();

        outputTexture = $gpu.device.createTexture({
            size: [width, height],
            format: "rgba8unorm",
            usage: GPUTextureUsage.STORAGE_BINDING | GPUTextureUsage.TEXTURE_BINDING,
        });

        computeBindGroup = $gpu.device.createBindGroup({
            layout: computePipeline.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: { buffer: uniforms.gpuBuffer } },
                { binding: 1, resource: outputTexture.createView() }
            ]
        });

        renderBindGroup = $gpu.device.createBindGroup({
            layout: renderPipeline.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: sampler },
                { binding: 1, resource: outputTexture.createView() }
            ]
        });

        render();
    }

    observers.resize = new ResizeObserver(resize);
    observers.resize.observe(canvas);

    async function render(targetContext = context, dims = null) {

        if (!canRender) {
            return;
            //console.warn("Cannot render; aborting render.");
            //console.trace();
        }

        dirty = true;

        while (true) {
            const frames = Atomics.load(framesInFlight, 0);

            if (frames > maxFramesInFlight) {
                //console.log("discard frame");
                return;
            }

            const old = Atomics.compareExchange(framesInFlight, 0, frames, frames+1);

            if (old === frames) {
                break;
            }
        }

        try {
            dims = dims || v2.of(width, height);

            const uniforms = compShader.bufferDefinitions["0,0"];
            uniforms.updateBuffers();

            dirty = false;

            const commandEncoder = $gpu.device.createCommandEncoder();

            const computePass = commandEncoder.beginComputePass();
            computePass.setPipeline(computePipeline);
            computePass.setBindGroup(0, computeBindGroup);
            computePass.dispatchWorkgroups(
                Math.ceil(dims.x / 16),
                Math.ceil(dims.y / 16),
                1
            );
            computePass.end();

            const renderPass = commandEncoder.beginRenderPass({
                colorAttachments: [
                    {
                        view: targetContext.getCurrentTexture().createView(),
                        loadOp: "clear",
                        storeOp: "store"
                    }
                ]
            });

            renderPass.setPipeline(renderPipeline);
            renderPass.setBindGroup(0, renderBindGroup);
            renderPass.draw(6); // 1 quad, 2 tris
            renderPass.end();

            $gpu.device.queue.submit([commandEncoder.finish()]);

            await $gpu.device.queue.onSubmittedWorkDone();
        }
        finally { Atomics.sub(framesInFlight, 0, 1); }

        if (dirty) render();
    }

    let lastMouse = v2.of(0,0);


    renderStack.addEventListener("pointermove", (e) => {
        const pMouse = v2.fromMouse(e, canvas);

        const dims = v2.of(width, height);
        const center = cart(
            params.center_low_x + params.center_high_x,
            params.center_low_y + params.center_high_y
        );
        const scale = 1.0 / params.zoom;
        const rotation = params.rotation;

        const cMouse = Complex.fromPixel(pMouse, dims, center, rotation, scale);

        const trajectory = computeTrajectory(
            cMouse,
            Math.min(params.iterations, 500),
            params.escape_distance
        );

        // Clear existing trajectory
        const existingPath = overlay.querySelector(".trajectory-path");
        if (existingPath) {
            existingPath.remove();
        }

        if (showTrajectory && trajectory.length > 1 && false) {
            const path = $svgElement("path");
            path.setAttribute("class", "trajectory-path");
            path.setAttribute("fill", "none");
            path.setAttribute("stroke", "lime");
            path.setAttribute("stroke-width", "2");
            path.setAttribute("opacity", "1.0");

            let pathData = "";
            for (let i = 0; i < trajectory.length; i++) {
                //trajectory[i].im = Math.abs(trajectory[i].im);
                const pixel = trajectory[i].toPixel(dims, center, rotation, scale);

                // Skip points outside visible area
                if (pixel.x < -10 || pixel.x > width + 10 ||
                    pixel.y < -10 || pixel.y > height + 10) {
                    //continue;
                }

                if (pathData === "") {
                    pathData = `M ${pixel.x} ${pixel.y}`;
                } else {
                    pathData += ` L ${pixel.x} ${pixel.y}`;
                }
            }

            if (pathData !== "") {
                path.setAttribute("d", pathData);
                overlay.appendChild(path);
            }
        }

        if (showTrajectory && trajectory.length > 1) {
            const group = $svgElement("g");
            group.setAttribute("class", "trajectory-path");

            for (let i = 0; i < trajectory.length; i++) {
                const pixel = trajectory[i].toPixel(dims, center, rotation, scale);

                // Skip points outside visible area
                if (pixel.x < -10 || pixel.x > width + 10 ||
                    pixel.y < -10 || pixel.y > height + 10) {
                    continue;
                }

                const point = $svgElement("circle");
                point.setAttribute("cx", pixel.x);
                point.setAttribute("cy", pixel.y);
                point.setAttribute("r", "2");
                point.setAttribute("fill", "lime");

                group.appendChild(point);
            }

            if (group.hasChildNodes()) {
                overlay.appendChild(group);
            }
        }


    });

    renderStack.$contextMenu = {
        items: [
            showControls,
            saveTrajectory,
            ["save frame", saveFrame],
            ["save 4x", () => offscreenRender(2)],
            ["save 9x", () => offscreenRender(3)],
            ["save 16x", () => offscreenRender(4)],
            toggleTrajectory,
            ["exit", exitRenderer]
        ]
    };

    canvasModule.addNavigation("2d", params, render);

    return { dom: [topmost], replace: true };
}

