# Linly-Talker-Stream (https://github.com/Kedreamix/Linly-Talker-Stream). Copyright [Linly-talker-stream@kedreamix]. Apache-2.0.
# Based on LiveTalking (C) 2024 LiveTalking@lipku https://github.com/lipku/LiveTalking (Apache-2.0).
# Modified for SprintForge (2026-10-13): pre-rendered clip playback (play_clip, queued with /human echo
# lines, see src/avatars/clips.py); is_speaking covers clips and queued speech; flush_talk also stops
# clips and custom states; a frame-count crossfade on every change of frame source; a readable boxed
# "AI-generated persona, not a real person" stamp in place of the "Linly-Talker-Stream" text; the last
# short audio chunk is padded to a full 20 ms; notify logs events without their text.
# Modified for SprintForge (2026-10-14): the stamp follows the profile (contract section 6): on the box-like
# profiles it is on unless the avatar's meta says "disclosure": false, on the laptop profile only when the
# meta says "synthetic": true, so a real person's avatar is never labelled "not a real person".
# Modified for SprintForge (2026-11-10): clip_problem also accepts a clip on the MuseTalk-prepared copy of its
# loop (meta render.musetalk_avatar), so Professor Duke's clips play while the box runs prof_duke_mt.

import math
import json
import torch
import numpy as np

import subprocess
import os
import time
import cv2
import glob
import resampy
from datetime import datetime

import queue
from queue import Queue
from threading import Thread, Event
from io import BytesIO
import soundfile as sf

import asyncio
from av import AudioFrame, VideoFrame

import av
from fractions import Fraction

from src.tts.factory import create_tts_engine
from src.utils.logging import logger
from src.utils.paths import is_box_profile
from src.avatars.clips import CLIP_AUDIOTYPE, CLIP_FPS, CLIP_KEY, ClipPlay
from src.avatars.loop_motion import PoseGlide, face_center, mirror_index as loop_mirror_index

from tqdm import tqdm

CROSSFADE_FRAMES = 5  # frames to fade over when the frame source changes (idle, lip sync, custom, clip)
AUDIO_FRAME_S = 0.02  # one 20 ms audio frame on the WebRTC audio track
DISCLOSURE_TEXT = 'AI-generated persona, not a real person'


def avatar_meta(avatar_id):
    """data/avatars/<id>/meta.json as a dict ({} when there is none or it cannot be read)."""
    try:
        with open(os.path.join('./data/avatars', str(avatar_id), 'meta.json'), encoding='utf-8') as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def disclosure_text(avatar_id):
    """The stamp text for an avatar, or None for no stamp (contract section 6).

    Box-like profiles (SF_PROFILE box or laptop8g): stamped unless the avatar's meta.json says
    "disclosure": false. Laptop profile (SF_PROFILE unset or laptop): stamped only when the meta says
    "synthetic": true, so a real person's avatar (Pat's own face) is never labelled "not a real person".
    A "disclosure" string in the meta replaces the default text."""
    meta = avatar_meta(avatar_id)
    value = meta.get('disclosure', True)
    if not is_box_profile() and meta.get('synthetic') is not True:
        return None
    if value is False:
        return None
    return value.strip() if isinstance(value, str) and value.strip() else DISCLOSURE_TEXT


class DisclosureStamp:
    """A boxed line along the bottom of each outgoing frame, sized to the frame (about 4% of its height,
    never wider than 92% of it): white text with strokes of 1 px or more on a dark box, so it stays
    readable after H.264. Hershey's '-' is as wide as an em dash, so hyphens are drawn as short strokes."""

    def __init__(self, text):
        self.text = text
        self._size = None
        self._layout = None

    def _measure(self, font, scale, thickness):
        """Width of the line and its parts: (text, x offset) for each run, (None, x offset) for each hyphen."""
        (hw, _), _ = cv2.getTextSize('-', font, scale, thickness)
        hyphen = max(3, int(round(hw * 0.55)))
        x, parts = 0, []
        for i, run in enumerate(self.text.split('-')):
            if i:
                parts.append((None, x))
                x += hyphen
            parts.append((run, x))
            x += cv2.getTextSize(run, font, scale, thickness)[0][0] if run else 0
        return x, hyphen, parts

    def _fit(self, h, w):
        font = cv2.FONT_HERSHEY_SIMPLEX
        tw, _, _ = self._measure(font, 1.0, 2)
        (_, th), _ = cv2.getTextSize(self.text, font, 1.0, 2)
        scale = min(0.92 * w / tw, max(12.0, 0.04 * h) / th)
        thickness = max(1, int(round(scale * 1.8)))
        tw, hyphen, parts = self._measure(font, scale, thickness)
        (_, th), base = cv2.getTextSize(self.text, font, scale, thickness)
        pad = max(3, int(round(th * 0.5)))
        x0 = max(0, (w - tw) // 2 - pad)
        x1 = min(w, x0 + tw + 2 * pad)
        y1 = h - max(2, int(round(h * 0.015)))
        y0 = max(0, y1 - th - base - 2 * pad)
        return font, scale, thickness, (x0, y0, x1, y1), (x0 + pad, y1 - pad - base), th, hyphen, parts

    def apply(self, frame):
        """A stamped copy of frame (the frame itself may be a shared idle or clip frame)."""
        h, w = frame.shape[:2]
        if self._size != (h, w):
            self._size, self._layout = (h, w), self._fit(h, w)
        font, scale, thickness, (x0, y0, x1, y1), (ox, oy), th, hyphen, parts = self._layout
        out = frame.copy()
        out[y0:y1, x0:x1] = cv2.convertScaleAbs(out[y0:y1, x0:x1], alpha=0.3)
        for run, dx in parts:
            if run is None:  # a hyphen: a short stroke at mid x-height
                y = oy - int(round(th * 0.38))
                gap = max(1, hyphen // 5)
                cv2.line(out, (ox + dx + gap, y), (ox + dx + hyphen - gap, y), (255, 255, 255), thickness, cv2.LINE_AA)
            elif run:
                cv2.putText(out, run, (ox + dx, oy), font, scale, (255, 255, 255), thickness, cv2.LINE_AA)
        return out


def read_imgs(img_list):
    frames = []
    logger.info('reading images...')
    for img_path in tqdm(img_list):
        frame = cv2.imread(img_path)
        frames.append(frame)
    return frames

def play_audio(quit_event,queue):        
    import pyaudio
    p = pyaudio.PyAudio()
    stream = p.open(
        rate=16000,
        channels=1,
        format=8,
        output=True,
        output_device_index=1,
    )
    stream.start_stream()
    while not quit_event.is_set():
        stream.write(queue.get(block=True))
    stream.close()

class BaseAvatar:
    def __init__(self, config):
        self.config = config
        self.sample_rate = 16000
        # 每个音频块对应一帧视频（例如 50fps 音频 -> 20ms 一个 chunk）
        self.chunk = self.sample_rate // config.audio.fps
        self.sessionid = self.config.sessionid

        # TTS 引擎负责把文本转成音频并推送到音频流
        self.tts = create_tts_engine(config.tts.type, config, self)
        self.speaking = False

        # 录制相关状态
        self.recording = False
        self._record_video_pipe = None
        self._record_audio_pipe = None
        self.width = self.height = 0
        self.current_record_file = None  # 当前录制的文件名

        # 自定义音视频循环播放相关
        self.curr_state=0
        self.custom_img_cycle = {}
        self.custom_audio_cycle = {}
        self.custom_audio_index = {}
        self.custom_index = {}
        self.custom_opt = {}
        self.__loadcustom()

        # SprintForge: the backend avatar folder this session renders (set by /offer), the idle-loop
        # counter that inference advances (exposed so idle resumes from a clip's last pose), and the
        # clips queued or playing (ClipPlay id -> ClipPlay; /interrupt_talk empties it).
        self.avatar_id = getattr(config.model, 'avatar_id', None)
        self.loop_index = 0
        self._clip_plays = {}
        self._clip_loop = None  # idle-loop counter of the clip frame _clip_frame last returned
        self._clip_left = None  # frames of that clip still to show, counting that one
        self._stamp = None
        self._voiced_until = 0.0  # monotonic time when speech already handed to the audio track is sent

    def put_msg_txt(self,msg,datainfo:dict={}):
        # 文本消息交给 TTS 处理
        self.tts.put_msg_txt(msg,datainfo)
    
    def put_audio_frame(self,audio_chunk,datainfo:dict={}): #16khz 20ms pcm
        # 直接把音频块推给音频流（用于 WebRTC / 录制）
        self.audio_stream.put_audio_frame(audio_chunk,datainfo)

    def put_audio_file(self,filebyte,datainfo:dict={}): 
        # 文件音频按 chunk 切片后送入音频流
        input_stream = BytesIO(filebyte)
        stream = self.__create_bytes_stream(input_stream)
        if stream.shape[0] % self.chunk:  # pad the last short chunk to a full 20 ms instead of dropping it
            stream = np.concatenate([stream, np.zeros(self.chunk - stream.shape[0] % self.chunk, dtype=stream.dtype)])
        streamlen = stream.shape[0]
        idx=0
        while streamlen >= self.chunk:  #and self.state==State.RUNNING
            self.put_audio_frame(stream[idx:idx+self.chunk],datainfo)
            streamlen -= self.chunk
            idx += self.chunk
    
    def __create_bytes_stream(self,byte_stream):
        stream, sample_rate = sf.read(byte_stream) # [T*sample_rate,] float64
        logger.info(f'[INFO]put audio stream {sample_rate}: {stream.shape}')
        stream = stream.astype(np.float32)

        if stream.ndim > 1:
            logger.info(f'[WARN] audio has {stream.shape[1]} channels, only use the first.')
            stream = stream[:, 0]
    
        if sample_rate != self.sample_rate and stream.shape[0]>0:
            logger.info(f'[WARN] audio sample rate is {sample_rate}, resampling into {self.sample_rate}.')
            stream = resampy.resample(x=stream, sr_orig=sample_rate, sr_new=self.sample_rate)

        return stream

    def flush_talk(self):
        # 清空 TTS 和音频流队列，快速打断当前发声
        # SprintForge: also drops queued and playing clips (their chunks still in flight are muted in
        # process_frames) and ends a custom state, so /interrupt_talk stops everything.
        self._clip_plays.clear()
        self.tts.flush_talk()
        self.audio_stream.flush_talk()
        self.curr_state = 0
        self._voiced_until = 0.0

    def is_speaking(self)->bool:
        # SprintForge: true while lip sync or a clip shows, a clip or line is queued or being synthesized,
        # audio is still queued (here or on the WebRTC audio track), or a custom state plays, so the
        # student's turn waits for all of it.
        if self.speaking or self._clip_plays or self.curr_state > 1 or self.tts.pending():
            return True
        if time.monotonic() < self._voiced_until:
            return True
        stream_queue = getattr(getattr(self, 'audio_stream', None), 'queue', None)
        return stream_queue is not None and not stream_queue.empty()

    def play_clip(self, clip):
        """Queue a loaded clip (src/avatars/clips.py) behind the lines already queued (POST /play_clip)."""
        play = ClipPlay(clip)
        self._clip_plays[play.id] = play
        self.tts.put_clip(play)
        return play

    def queue_clip_audio(self, play):
        """Push a clip's audio in 20 ms chunks tagged with the clip. Runs on the TTS thread when the clip
        reaches the front of the queue, so it plays in order with the echo lines around it."""
        clip = play.clip
        audio = clip.audio
        if audio.shape[0] % self.chunk:  # pad the last short chunk to a full 20 ms
            audio = np.concatenate([audio, np.zeros(self.chunk - audio.shape[0] % self.chunk, dtype=np.float32)])
        count = audio.shape[0] // self.chunk
        per_frame = max(1, int(round(self.sample_rate / CLIP_FPS / self.chunk)))  # 2 chunks per video frame
        for k in range(count):
            if play.id not in self._clip_plays:
                break  # interrupted
            datainfo = {CLIP_KEY: play.id, 'f': k // per_frame, 'loop': clip.loop_start + k // per_frame}
            if k == 0:
                datainfo['status'] = 'start'
            if k == count - 1:
                datainfo['status'] = 'end'
            self.put_audio_frame(audio[k * self.chunk:(k + 1) * self.chunk], datainfo)

    def clip_problem(self, clip):
        """Why a clip cannot play on this avatar (POST /play_clip answers 409), or None.

        A clip belongs to the avatar its meta names ("avatar_id") and to the MuseTalk-prepared copy of the
        same loop it was rendered on ("render.musetalk_avatar"). Professor Duke's clips say prof_duke and
        prof_duke_mt, which share one set of loop frames, so they play whichever of the two is live
        (2026-11-10: with only the first check, every clip was refused once the box ran prof_duke_mt)."""
        wanted = clip.meta.get('avatar_id')
        render = clip.meta.get('render')
        twin = render.get('musetalk_avatar') if isinstance(render, dict) else None
        if wanted and self.avatar_id not in (wanted, twin):
            return f'clip was rendered for avatar {wanted}, this session runs {self.avatar_id}'
        frames = getattr(self, 'frame_list_cycle', None)
        if frames:
            h, w = frames[0].shape[:2]
            if tuple(clip.size) != (h, w):
                return f'clip frames are {clip.size[1]}x{clip.size[0]}, the avatar is {w}x{h}'
        return None

    def _clip_frame(self, audio_frames):
        """The clip frame for this video frame (or None) and the audio frames to send. Chunks of a clip
        that /interrupt_talk dropped while they were in flight are muted and shown as idle."""
        frame = None
        for i, (chunk, atype, ep) in enumerate(audio_frames):
            if atype != CLIP_AUDIOTYPE:
                continue
            play = self._clip_plays.get(ep.get(CLIP_KEY))
            if play is None:
                audio_frames = list(audio_frames)
                audio_frames[i] = (np.zeros_like(chunk), 1, None)
                continue
            if frame is None:
                frame = play.clip.frame(ep['f'])
                self._clip_loop = ep.get('loop')
                self._clip_left = len(play.clip.frames) - int(ep['f'])
            if ep.get('status') == 'end':
                self._clip_plays.pop(ep[CLIP_KEY], None)
        return frame, audio_frames

    # face box layout of coord_list_cycle: 'xyxy' (MuseTalk) or 'yyxx' (Wav2Lip); None turns the clip glide off
    coord_order = None

    def _face_center(self, loop_frame):
        """Centre of the face on idle-loop frame `loop_frame`, or None when it is not known."""
        coords = getattr(self, 'coord_list_cycle', None)
        if loop_frame is None or not self.coord_order or not coords:
            return None
        try:
            return face_center(coords[loop_frame], self.coord_order)
        except (IndexError, TypeError, ValueError):
            return None

    def _clip_loop_frame(self):
        """The idle-loop frame the current clip frame was rendered on (clips.py: mirror(loop_start + j))."""
        coords = getattr(self, 'coord_list_cycle', None)
        if self._clip_loop is None or not coords:
            return None
        try:
            return loop_mirror_index(len(coords), int(self._clip_loop))
        except (TypeError, ValueError):
            return None

    def _stamp_frame(self, frame):
        if self._stamp is None:
            text = disclosure_text(self.avatar_id)
            self._stamp = DisclosureStamp(text) if text else False
        return self._stamp.apply(frame) if self._stamp else frame

    def __loadcustom(self):
        # 读取自定义音视频素材（用于特殊动作/表情）
        for item in self.config.customopt:
            logger.info(item)
            input_img_list = glob.glob(os.path.join(item['imgpath'], '*.[jpJP][pnPN]*[gG]'))
            input_img_list = sorted(input_img_list, key=lambda x: int(os.path.splitext(os.path.basename(x))[0]))
            self.custom_img_cycle[item['audiotype']] = read_imgs(input_img_list)
            self.custom_audio_cycle[item['audiotype']], sample_rate = sf.read(item['audiopath'], dtype='float32')
            self.custom_audio_index[item['audiotype']] = 0
            self.custom_index[item['audiotype']] = 0
            self.custom_opt[item['audiotype']] = item

    def init_customindex(self):
        self.curr_state=0
        for key in self.custom_audio_index:
            self.custom_audio_index[key]=0
        for key in self.custom_index:
            self.custom_index[key]=0

    def notify(self,eventpoint):
        # SprintForge: without the line's text (follow-ups are built from student answers)
        if isinstance(eventpoint, dict) and 'text' in eventpoint:
            eventpoint = {k: v for k, v in eventpoint.items() if k != 'text'}
        logger.info("notify:%s",eventpoint)

    def mirror_index(self,size, index):
        # 通过镜像索引实现正反往返播放
        #size = len(self.coord_list_cycle)
        turn = index // size
        res = index % size
        if turn % 2 == 0:
            return res
        else:
            return size - res - 1 
    
    def get_audio_stream(self,audiotype):
        # 按 chunk 切片返回自定义音频片段
        idx = self.custom_audio_index[audiotype]
        stream = self.custom_audio_cycle[audiotype][idx:idx+self.chunk]
        self.custom_audio_index[audiotype] += self.chunk
        if self.custom_audio_index[audiotype]>=self.custom_audio_cycle[audiotype].shape[0]:
            self.curr_state = 1  #当前视频不循环播放，切换到静音状态
        return stream
    
    def set_custom_state(self,audiotype, reinit=True):
        print('set_custom_state:',audiotype)
        if self.custom_audio_index.get(audiotype) is None:
            return
        self.curr_state = audiotype
        if reinit:
            self.custom_audio_index[audiotype] = 0
            self.custom_index[audiotype] = 0

    def process_frames(self,quit_event,loop=None,audio_track=None,video_track=None):
        logger.info(f'[帧处理] process_frames 线程启动, sessionid={self.config.sessionid}')
        # SprintForge: when the frame source changes (idle loop, lip sync, custom video, clip), the last
        # frame shown fades into the new source over CROSSFADE_FRAMES frames. This replaces the old
        # wall-clock transition, which was switched off and only knew speaking and silent.
        source = None
        last_frame = None
        fade_from = None
        fade_left = 0
        # SprintForge (2026-11-11): a clip starts on its own loop frame (loop_start, 0 for every bank clip),
        # wherever the idle loop is, so the head jumped a few pixels at each question. The glide starts the
        # clip where the head was and eases it onto the clip's pose (src/avatars/loop_motion.py).
        glide = PoseGlide()
        shown_loop_frame = None  # loop frame under the idle or lip-sync picture last shown

        while not quit_event.is_set():
            try:
                res_frame,idx,audio_frames = self.res_frame_queue.get(block=True, timeout=1)
            except queue.Empty:
                continue

            clip_frame, audio_frames = self._clip_frame(audio_frames)
            if clip_frame is not None:  # a pre-rendered clip shows its own frame (inference was skipped)
                self.speaking = True
                new_source = 'clip'
                if source != 'clip':
                    glide.start(self._face_center(shown_loop_frame), self._face_center(self._clip_loop_frame()),
                                self._clip_left)
                target_frame = glide.apply(clip_frame)
                shown_loop_frame = None
            elif audio_frames[0][1]!=0 and audio_frames[1][1]!=0:  # 静音时使用静态帧或自定义视频
                self.speaking = False
                audiotype = audio_frames[0][1]
                if self.custom_index.get(audiotype) is not None: #有自定义视频
                    mirindex = self.mirror_index(len(self.custom_img_cycle[audiotype]),self.custom_index[audiotype])
                    target_frame = self.custom_img_cycle[audiotype][mirindex]
                    self.custom_index[audiotype] += 1
                    new_source = ('custom', audiotype)
                    shown_loop_frame = None
                else:
                    target_frame = self.frame_list_cycle[idx]
                    new_source = 'idle'
                    shown_loop_frame = idx
                glide.stop()
            else:
                self.speaking = True
                try:
                    target_frame = self.paste_back_frame(res_frame,idx)
                except Exception as e:
                    logger.warning(f"paste_back_frame error: {e}")
                    continue
                new_source = 'lipsync'
                shown_loop_frame = idx
                glide.stop()

            if new_source != source:
                if last_frame is not None:
                    fade_from, fade_left = last_frame, CROSSFADE_FRAMES
                source = new_source
            if fade_left > 0 and fade_from.shape == target_frame.shape:
                alpha = (CROSSFADE_FRAMES + 1 - fade_left) / (CROSSFADE_FRAMES + 1)
                combine_frame = cv2.addWeighted(fade_from, 1 - alpha, target_frame, alpha, 0)
                fade_left -= 1
            else:
                fade_left = 0
                combine_frame = target_frame
            last_frame = combine_frame  # may be a shared idle or clip frame, so it is never drawn on

            image = self._stamp_frame(combine_frame)
            new_frame = VideoFrame.from_ndarray(image, format="bgr24")
            # 子线程推送到 WebRTC 队列
            asyncio.run_coroutine_threadsafe(video_track._queue.put((new_frame,None)), loop)
            self.record_video_data(image)

            if any(t == 0 or t == CLIP_AUDIOTYPE for _, t, _ in audio_frames):
                # speech or clip audio: it plays once the frames already on the audio track are sent
                queued = getattr(getattr(audio_track, '_queue', None), 'qsize', lambda: 0)()
                self._voiced_until = time.monotonic() + (queued + len(audio_frames)) * AUDIO_FRAME_S
            for audio_frame in audio_frames:
                frame,type,eventpoint = audio_frame
                if type == CLIP_AUDIOTYPE:  # only a clip's start and end reach notify
                    eventpoint = {'status': eventpoint['status'], CLIP_KEY: eventpoint[CLIP_KEY]} if 'status' in eventpoint else None
                frame = (frame * 32767).astype(np.int16)

                new_frame = AudioFrame(format='s16', layout='mono', samples=frame.shape[0])
                new_frame.planes[0].update(frame.tobytes())
                new_frame.sample_rate=16000
                # 子线程推送到 WebRTC 队列
                asyncio.run_coroutine_threadsafe(audio_track._queue.put((new_frame,eventpoint)), loop)
                self.record_audio_data(frame)
        logger.info('basereal process_frames thread stop') 


    def start_recording(self):
        """开始录制视频"""
        logger.info(f'[录制] start_recording 被调用, sessionid={self.config.sessionid}')
        logger.info(f'[录制] 当前 recording 状态: {self.recording}')
        logger.info(f'[录制] 当前视频尺寸: width={self.width}, height={self.height}')
        
        if self.recording:
            logger.warning(f'[录制] 已经在录制中，忽略本次调用')
            return

        # 等到首帧拿到真实尺寸后再启动 ffmpeg
        self.recording = True
        if self.width == 0 or self.height == 0:
            logger.info(f'[录制] 视频尺寸未初始化，将在第一帧数据到达时启动 ffmpeg 进程')
            return
        
        # 如果尺寸已知，立即启动 ffmpeg 进程
        self._init_recording_pipes()
    
    def _init_recording_pipes(self):
        """初始化录制管道（需要在 width/height 已知后调用）"""
        if self._record_video_pipe is not None:
            return  # 已经初始化过了
        
        logger.info(f'[录制] 初始化 ffmpeg 进程，视频尺寸: {self.width}x{self.height}')
        
        command = ['ffmpeg',
                    '-y', '-an',
                    '-f', 'rawvideo',
                    '-vcodec','rawvideo',
                    '-pix_fmt', 'bgr24', #像素格式
                    '-s', "{}x{}".format(self.width, self.height),
                    '-r', str(25),
                    '-i', '-',
                    '-pix_fmt', 'yuv420p', 
                    '-vcodec', "h264",
                    #'-f' , 'flv',                  
                    f'temp{self.config.sessionid}.mp4']
        logger.info(f'[录制] 启动视频录制进程: {" ".join(command)}')
        self._record_video_pipe = subprocess.Popen(command, shell=False, stdin=subprocess.PIPE)
        logger.info(f'[录制] 视频录制进程 PID: {self._record_video_pipe.pid}')

        acommand = ['ffmpeg',
                    '-y', '-vn',
                    '-f', 's16le',
                    #'-acodec','pcm_s16le',
                    '-ac', '1',
                    '-ar', '16000',
                    '-i', '-',
                    '-acodec', 'aac',
                    #'-f' , 'wav',                  
                    f'temp{self.config.sessionid}.aac']
        logger.info(f'[录制] 启动音频录制进程: {" ".join(acommand)}')
        self._record_audio_pipe = subprocess.Popen(acommand, shell=False, stdin=subprocess.PIPE)
        logger.info(f'[录制] 音频录制进程 PID: {self._record_audio_pipe.pid}')
        logger.info(f'[录制] ffmpeg 进程初始化完成')
    
    def record_video_data(self,image):
        # 首帧到来时写入真实尺寸
        if self.width == 0:
            print("image.shape:",image.shape)
            self.height,self.width,_ = image.shape
        if self.recording:
            self._record_video_pipe.stdin.write(image.tostring())

    def record_audio_data(self,frame):
        if self.recording:
            self._record_audio_pipe.stdin.write(frame.tostring())
    
    def stop_recording(self):
        """停止录制视频"""
        logger.info(f'[录制] stop_recording 被调用, sessionid={self.config.sessionid}')
        logger.info(f'[录制] 当前 recording 状态: {self.recording}')
        
        if not self.recording:
            logger.warning(f'[录制] 当前未在录制状态，忽略停止请求')
            return
        
        self.recording = False
        
        # 检查是否已经初始化了管道
        if self._record_video_pipe is None or self._record_audio_pipe is None:
            logger.warning(f'[录制] ffmpeg 进程未初始化（可能尚未收到第一帧数据），无法停止录制')
            return
        
        logger.info(f'[录制] 开始关闭录制进程...')
        
        try:
            self._record_video_pipe.stdin.close()
            logger.info(f'[录制] 视频管道已关闭，等待进程结束...')
            self._record_video_pipe.wait()
            logger.info(f'[录制] 视频录制进程已结束')
        except Exception as e:
            logger.error(f'[录制] 关闭视频录制进程失败: {e}')
        
        try:
            self._record_audio_pipe.stdin.close()
            logger.info(f'[录制] 音频管道已关闭，等待进程结束...')
            self._record_audio_pipe.wait()
            logger.info(f'[录制] 音频录制进程已结束')
        except Exception as e:
            logger.error(f'[录制] 关闭音频录制进程失败: {e}')
        
        # 重置管道
        self._record_video_pipe = None
        self._record_audio_pipe = None
        
        # 生成唯一文件名（带时间戳）
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        records_dir = 'data/records'
        os.makedirs(records_dir, exist_ok=True)
        
        video_file = f'temp{self.config.sessionid}.mp4'
        audio_file = f'temp{self.config.sessionid}.aac'
        output_file = f'{records_dir}/record_{timestamp}_session{self.config.sessionid}.mp4'
        
        logger.info(f'[录制] 检查临时文件:')
        logger.info(f'[录制]   视频文件: {video_file}, 存在: {os.path.exists(video_file)}')
        if os.path.exists(video_file):
            logger.info(f'[录制]   视频文件大小: {os.path.getsize(video_file)} bytes')
        logger.info(f'[录制]   音频文件: {audio_file}, 存在: {os.path.exists(audio_file)}')
        if os.path.exists(audio_file):
            logger.info(f'[录制]   音频文件大小: {os.path.getsize(audio_file)} bytes')
        
        cmd_combine_audio = f"ffmpeg -y -i {audio_file} -i {video_file} -c:v copy -c:a copy {output_file}"
        logger.info(f'[录制] 合并音视频命令: {cmd_combine_audio}')
        result = os.system(cmd_combine_audio)
        logger.info(f'[录制] 合并命令返回值: {result}')
        
        if os.path.exists(output_file):
            logger.info(f'[录制] ✓ 录制完成! 输出文件: {output_file}, 大小: {os.path.getsize(output_file)} bytes')
            self.current_record_file = output_file  # 保存文件路径
        else:
            logger.error(f'[录制] ✗ 输出文件未生成: {output_file}')
            self.current_record_file = None
        
        # 清理临时文件
        try:
            if os.path.exists(video_file):
                os.remove(video_file)
                logger.info(f'[录制] 已删除临时视频文件: {video_file}')
            if os.path.exists(audio_file):
                os.remove(audio_file)
                logger.info(f'[录制] 已删除临时音频文件: {audio_file}')
        except Exception as e:
            logger.warning(f'[录制] 清理临时文件失败: {e}')
