package com.clip.postest.periph;

import android.app.Activity;
import android.content.Context;
import android.content.pm.PackageManager;
import android.graphics.ImageFormat;
import android.graphics.SurfaceTexture;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.os.Environment;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Log;
import android.util.Size;
import android.view.Surface;
import android.view.TextureView;
import android.view.View;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.LinearLayout;
import android.widget.Spinner;
import android.widget.TextView;

import com.clip.postest.util.Bg;
import com.clip.postest.util.Ui;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** Standard Android Camera2: enumerate cameras, live preview, JPEG capture, torch. */
public class Camera2Controller {
    private static final String TAG = "CamCtl";

    private Activity act;
    private TextView status;
    private TextureView texture;
    private Spinner spinner;

    private CameraManager cm;
    private final List<String> ids = new ArrayList<>();
    private String selectedId;
    private String torchId;
    private boolean torchOn;

    private HandlerThread thread;
    private Handler bg;
    private CameraDevice device;
    private CameraCaptureSession session;
    private ImageReader jpegReader;
    private Size previewSize = new Size(1280, 720);
    private boolean surfaceReady;

    public Camera2Controller(Activity a) { this.act = a; }

    public View createView(Context ctx) {
        cm = (CameraManager) ctx.getSystemService(Context.CAMERA_SERVICE);

        LinearLayout root = Ui.col(ctx);
        root.addView(Ui.label(ctx, "CAMERA  —  Camera2 (preview / capture / torch)"));

        spinner = new Spinner(ctx);
        List<String> labels = enumerate();
        ArrayAdapter<String> ad = new ArrayAdapter<>(ctx, android.R.layout.simple_spinner_dropdown_item, labels);
        spinner.setAdapter(ad);
        spinner.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override public void onItemSelected(AdapterView<?> p, View v, int pos, long id) {
                if (pos < ids.size()) selectedId = ids.get(pos);
            }
            @Override public void onNothingSelected(AdapterView<?> p) {}
        });
        if (!ids.isEmpty()) selectedId = ids.get(0);
        root.addView(spinner);

        LinearLayout r1 = Ui.row(ctx);
        r1.addView(Ui.button(ctx, "Open", v -> openSelected()));
        r1.addView(Ui.button(ctx, "Capture", v -> capture()));
        r1.addView(Ui.button(ctx, "Torch", v -> toggleTorch()));
        r1.addView(Ui.button(ctx, "Close", v -> closeCamera()));
        root.addView(r1);

        texture = new TextureView(ctx);
        texture.setSurfaceTextureListener(new TextureView.SurfaceTextureListener() {
            @Override public void onSurfaceTextureAvailable(SurfaceTexture s, int w, int h) { surfaceReady = true; }
            @Override public void onSurfaceTextureSizeChanged(SurfaceTexture s, int w, int h) {}
            @Override public boolean onSurfaceTextureDestroyed(SurfaceTexture s) { surfaceReady = false; return true; }
            @Override public void onSurfaceTextureUpdated(SurfaceTexture s) {}
        });
        root.addView(texture, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 2f));

        status = Ui.status(ctx);
        root.addView(Ui.scroll(ctx, status), new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        startBg();
        return root;
    }

    private List<String> enumerate() {
        List<String> labels = new ArrayList<>();
        try {
            for (String id : cm.getCameraIdList()) {
                CameraCharacteristics c = cm.getCameraCharacteristics(id);
                Integer facing = c.get(CameraCharacteristics.LENS_FACING);
                Boolean flash = c.get(CameraCharacteristics.FLASH_INFO_AVAILABLE);
                String f = facing == null ? "?" :
                        facing == CameraCharacteristics.LENS_FACING_FRONT ? "FRONT" :
                        facing == CameraCharacteristics.LENS_FACING_BACK ? "BACK" : "EXTERNAL";
                ids.add(id);
                labels.add("cam " + id + "  (" + f + (Boolean.TRUE.equals(flash) ? ", flash" : "") + ")");
                if (Boolean.TRUE.equals(flash) && torchId == null) torchId = id;
            }
            log("found " + ids.size() + " camera(s): " + labels);
        } catch (Throwable t) {
            labels.add("(enumeration failed)");
            log("enumerate ERR " + t);
        }
        return labels;
    }

    private void startBg() {
        thread = new HandlerThread("cam-bg");
        thread.start();
        bg = new Handler(thread.getLooper());
    }

    private boolean hasCameraPerm() {
        return act.checkSelfPermission(android.Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED;
    }

    private void openSelected() {
        if (selectedId == null) { log("no camera selected"); return; }
        if (!hasCameraPerm()) {
            log("CAMERA permission not granted — requesting");
            act.requestPermissions(new String[]{android.Manifest.permission.CAMERA}, 42);
            return;
        }
        if (!surfaceReady || texture.getSurfaceTexture() == null) { log("preview surface not ready yet, try again"); return; }
        closeCamera();
        try {
            choosePreviewSize(selectedId);
            SurfaceTexture st = texture.getSurfaceTexture();
            st.setDefaultBufferSize(previewSize.getWidth(), previewSize.getHeight());
            log("opening cam " + selectedId + " preview=" + previewSize);
            cm.openCamera(selectedId, stateCb, bg);
        } catch (Throwable t) { log("openCamera ERR " + t); }
    }

    private void choosePreviewSize(String id) {
        try {
            CameraCharacteristics c = cm.getCameraCharacteristics(id);
            StreamConfigurationMap map = c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
            if (map == null) return;
            Size best = null;
            for (Size s : map.getOutputSizes(SurfaceTexture.class)) {
                if (s.getWidth() <= 1280 && s.getHeight() <= 960) {
                    if (best == null || (long) s.getWidth() * s.getHeight() > (long) best.getWidth() * best.getHeight()) best = s;
                }
            }
            if (best != null) previewSize = best;
            Size[] jpeg = map.getOutputSizes(ImageFormat.JPEG);
            Size jbest = jpeg[0];
            for (Size s : jpeg) if ((long) s.getWidth() * s.getHeight() > (long) jbest.getWidth() * jbest.getHeight()) jbest = s;
            jpegReader = ImageReader.newInstance(jbest.getWidth(), jbest.getHeight(), ImageFormat.JPEG, 2);
            jpegReader.setOnImageAvailableListener(imgCb, bg);
        } catch (Throwable t) { log("size ERR " + t); }
    }

    private final CameraDevice.StateCallback stateCb = new CameraDevice.StateCallback() {
        @Override public void onOpened(CameraDevice cd) {
            device = cd;
            log("onOpened " + cd.getId());
            startPreview();
        }
        @Override public void onDisconnected(CameraDevice cd) { log("onDisconnected"); cd.close(); device = null; }
        @Override public void onError(CameraDevice cd, int err) { log("onError " + err); cd.close(); device = null; }
    };

    private void startPreview() {
        try {
            SurfaceTexture st = texture.getSurfaceTexture();
            Surface preview = new Surface(st);
            List<Surface> outs = new ArrayList<>();
            outs.add(preview);
            if (jpegReader != null) outs.add(jpegReader.getSurface());
            final CaptureRequest.Builder b = device.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
            b.addTarget(preview);
            device.createCaptureSession(outs, new CameraCaptureSession.StateCallback() {
                @Override public void onConfigured(CameraCaptureSession s) {
                    session = s;
                    try {
                        b.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE);
                        s.setRepeatingRequest(b.build(), null, bg);
                        log("preview running");
                    } catch (Throwable t) { log("preview ERR " + t); }
                }
                @Override public void onConfigureFailed(CameraCaptureSession s) { log("session configure FAILED"); }
            }, bg);
        } catch (Throwable t) { log("startPreview ERR " + t); }
    }

    private void capture() {
        if (device == null || session == null || jpegReader == null) { log("open camera first"); return; }
        try {
            CaptureRequest.Builder b = device.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE);
            b.addTarget(jpegReader.getSurface());
            b.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE);
            session.capture(b.build(), new CameraCaptureSession.CaptureCallback() {
                @Override public void onCaptureCompleted(CameraCaptureSession s, CaptureRequest r, android.hardware.camera2.TotalCaptureResult res) {
                    log("capture completed");
                }
            }, bg);
        } catch (Throwable t) { log("capture ERR " + t); }
    }

    private final ImageReader.OnImageAvailableListener imgCb = reader -> {
        Image img = null;
        try {
            img = reader.acquireLatestImage();
            ByteBuffer buf = img.getPlanes()[0].getBuffer();
            byte[] data = new byte[buf.remaining()];
            buf.get(data);
            File dir = act.getExternalFilesDir(Environment.DIRECTORY_PICTURES);
            File out = new File(dir, "cam_" + selectedId + "_" + System.nanoTime() + ".jpg");
            FileOutputStream fos = new FileOutputStream(out);
            fos.write(data);
            fos.close();
            log("saved " + out.getAbsolutePath() + " (" + data.length + " bytes)");
        } catch (Throwable t) {
            log("save ERR " + t);
        } finally {
            if (img != null) img.close();
        }
    };

    private void toggleTorch() {
        if (torchId == null) { log("no camera with flash"); return; }
        try {
            torchOn = !torchOn;
            cm.setTorchMode(torchId, torchOn);
            log("torch " + (torchOn ? "ON" : "OFF") + " (cam " + torchId + ")");
        } catch (Throwable t) { log("torch ERR " + t); }
    }

    private void closeCamera() {
        try { if (session != null) { session.close(); session = null; } } catch (Throwable ignore) {}
        try { if (device != null) { device.close(); device = null; } } catch (Throwable ignore) {}
        try { if (jpegReader != null) { jpegReader.close(); jpegReader = null; } } catch (Throwable ignore) {}
    }

    private void log(String s) {
        Log.i(TAG, s);
        Bg.post(() -> { if (status != null) status.setText(s + "\n" + status.getText()); });
    }

    public void destroy() {
        closeCamera();
        if (torchOn && torchId != null) { try { cm.setTorchMode(torchId, false); } catch (Throwable ignore) {} }
        if (thread != null) thread.quitSafely();
    }

    public void onPermissionResult() {
        if (hasCameraPerm()) log("CAMERA granted — tap Open");
    }
}
