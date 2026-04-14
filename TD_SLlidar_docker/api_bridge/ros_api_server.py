# api_bridge/ros_api_server.py

import asyncio
import json
import subprocess
import os
import signal
import logging
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Optional, Dict, Any, List, Set
from datetime import datetime, timedelta
from fastapi import FastAPI, WebSocket, HTTPException, Depends, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, validator, Field
import uvicorn
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import LaserScan
import threading
import time
import hashlib
import secrets
from contextlib import asynccontextmanager

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Security configuration
API_KEY = os.getenv("LIDAR_API_KEY", secrets.token_urlsafe(32))
security = HTTPBearer()

# CORS configuration - restrict to specific origins
ALLOWED_ORIGINS = [
    "http://localhost:3000",  # Development frontend
    "http://127.0.0.1:3000",
    "http://localhost:8080",
    "http://127.0.0.1:8080",
    # Add your TouchDesigner machine IP here
]

# Global state management
class GlobalState:
    def __init__(self):
        self.current_ros_process: Optional[subprocess.Popen] = None
        self.scan_data_buffer: deque = deque(maxlen=100)  # Fixed size buffer
        self.websocket_clients: Set[WebSocket] = set()
        self.ros_node: Optional['LidarControlNode'] = None
        self.event_loop: Optional[asyncio.AbstractEventLoop] = None
        self.executor = ThreadPoolExecutor(max_workers=2)
        self.lock = asyncio.Lock()
        
global_state = GlobalState()

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    global_state.event_loop = asyncio.get_event_loop()
    # Start ROS2 node in background thread
    ros_thread = threading.Thread(target=run_ros_node, daemon=True)
    ros_thread.start()
    logger.info("ROS2 node started")
    yield
    # Shutdown
    if global_state.current_ros_process:
        await stop_lidar_internal()
    global_state.executor.shutdown(wait=True)
    logger.info("Application shutdown")

app = FastAPI(lifespan=lifespan, title="LIDAR Control API", version="2.0.0")

# Secure CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)

# Validation patterns
VALID_LIDAR_MODELS = {
    "a1", "a2m7", "a2m8", "a2m12", "a3", 
    "s1", "s2", "s3", "c1", "t1"
}

VALID_SERIAL_PORT_PATTERN = re.compile(r'^/dev/tty[A-Z]+[0-9]+$')
VALID_FRAME_ID_PATTERN = re.compile(r'^[a-zA-Z][a-zA-Z0-9_]*$')

# Authentication dependency
async def verify_api_key(credentials: HTTPAuthorizationCredentials = Depends(security)):
    """Verify API key authentication"""
    if credentials.credentials != API_KEY:
        logger.warning(f"Invalid API key attempt from credentials")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return credentials.credentials

class LaunchRequest(BaseModel):
    lidar_model: str = Field(..., description="LIDAR model identifier")
    serial_port: str = Field(default="/dev/ttyUSB0", description="Serial port path")
    baudrate: Optional[int] = Field(None, ge=9600, le=2000000, description="Serial baudrate")
    frame_id: str = Field(default="laser", min_length=1, max_length=50, description="ROS frame ID")
    scan_mode: Optional[str] = Field(None, description="Scan mode")
    
    @validator('lidar_model')
    def validate_lidar_model(cls, v):
        if v not in VALID_LIDAR_MODELS:
            raise ValueError(f'Invalid lidar model. Must be one of: {", ".join(VALID_LIDAR_MODELS)}')
        return v
    
    @validator('serial_port')
    def validate_serial_port(cls, v):
        if not VALID_SERIAL_PORT_PATTERN.match(v):
            raise ValueError('Invalid serial port format. Must be like /dev/ttyUSB0')
        return v
    
    @validator('frame_id')
    def validate_frame_id(cls, v):
        if not VALID_FRAME_ID_PATTERN.match(v):
            raise ValueError('Invalid frame_id. Must start with letter and contain only alphanumeric and underscore')
        return v
    
    @validator('scan_mode')
    def validate_scan_mode(cls, v):
        if v is not None and v not in ["Standard", "Express", "Boost"]:
            raise ValueError('Invalid scan_mode. Must be Standard, Express, or Boost')
        return v

class LidarControlNode(Node):
    """ROS2 Node for monitoring lidar data"""
    
    def __init__(self):
        super().__init__('lidar_monitor')
        self.subscription = self.create_subscription(
            LaserScan,
            'scan',
            self.scan_callback,
            10
        )
        logger.info("LidarControlNode initialized")
        
    def scan_callback(self, msg):
        try:
            # Prepare data for TouchDesigner with data validation
            ranges = list(msg.ranges[:360]) if len(msg.ranges) > 360 else list(msg.ranges)
            intensities = list(msg.intensities[:360]) if len(msg.intensities) > 360 else list(msg.intensities)
            
            scan_data = {
                'timestamp': time.time(),
                'angle_min': float(msg.angle_min),
                'angle_max': float(msg.angle_max),
                'angle_increment': float(msg.angle_increment),
                'ranges': ranges,
                'intensities': intensities
            }
            
            # Thread-safe buffer management using deque
            global_state.scan_data_buffer.append(scan_data)
            
            # Schedule broadcast in event loop thread-safely
            if global_state.event_loop and not global_state.event_loop.is_closed():
                asyncio.run_coroutine_threadsafe(
                    broadcast_scan_data(scan_data),
                    global_state.event_loop
                )
                
        except Exception as e:
            logger.error(f"Error in scan callback: {e}")

async def broadcast_scan_data(data: Dict[str, Any]):
    """Broadcast scan data to all connected WebSocket clients with proper error handling"""
    if not global_state.websocket_clients:
        return
        
    # Create a copy to avoid modification during iteration
    clients_to_notify = list(global_state.websocket_clients)
    clients_to_remove = []
    
    for client in clients_to_notify:
        try:
            await client.send_json(data)
        except Exception as e:
            logger.warning(f"Failed to send data to WebSocket client: {e}")
            clients_to_remove.append(client)
    
    # Remove failed clients
    for client in clients_to_remove:
        global_state.websocket_clients.discard(client)
        logger.info(f"Removed disconnected WebSocket client")

@app.post("/launch")
async def launch_lidar(request: LaunchRequest, api_key: str = Depends(verify_api_key)):
    """Launch sllidar with specified model"""
    async with global_state.lock:
        try:
            logger.info(f"Launching LIDAR model: {request.lidar_model}")
            
            # Stop current process if running
            if global_state.current_ros_process:
                await stop_lidar_internal()
            
            # Build launch command with validated inputs
            launch_file = f"sllidar_{request.lidar_model}_launch.py"
            cmd = [
                "ros2", "launch", "sllidar_ros2", launch_file,
                f"serial_port:={request.serial_port}",
                f"frame_id:={request.frame_id}"
            ]
            
            if request.baudrate:
                cmd.append(f"serial_baudrate:={request.baudrate}")
            
            if request.scan_mode:
                cmd.append(f"scan_mode:={request.scan_mode}")
            
            # Launch ROS2 node with proper error handling
            global_state.current_ros_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                preexec_fn=os.setsid
            )
            
            # Wait and verify process started correctly
            await asyncio.sleep(2)
            
            if global_state.current_ros_process.poll() is None:
                logger.info(f"LIDAR {request.lidar_model} launched successfully, PID: {global_state.current_ros_process.pid}")
                return {
                    "status": "success",
                    "message": f"Lidar {request.lidar_model} launched",
                    "pid": global_state.current_ros_process.pid
                }
            else:
                # Get error details from stderr
                _, stderr = global_state.current_ros_process.communicate()
                error_msg = stderr.decode() if stderr else "Unknown error"
                logger.error(f"Failed to launch LIDAR: {error_msg}")
                global_state.current_ros_process = None
                raise HTTPException(
                    status_code=500,
                    detail="Failed to launch LIDAR. Check device connection and permissions."
                )
                
        except subprocess.SubprocessError as e:
            logger.error(f"Subprocess error launching LIDAR: {e}")
            raise HTTPException(
                status_code=500,
                detail="Failed to start LIDAR process. Check system configuration."
            )
        except Exception as e:
            logger.error(f"Unexpected error launching LIDAR: {e}")
            raise HTTPException(
                status_code=500,
                detail="Internal server error. Please try again."
            )

async def stop_lidar_internal():
    """Internal function to stop LIDAR process"""
    if global_state.current_ros_process:
        try:
            # Graceful shutdown first
            os.killpg(os.getpgid(global_state.current_ros_process.pid), signal.SIGTERM)
            try:
                global_state.current_ros_process.wait(timeout=5)
                logger.info("LIDAR process stopped gracefully")
            except subprocess.TimeoutExpired:
                # Force kill if graceful shutdown fails
                logger.warning("LIDAR process didn't stop gracefully, force killing")
                global_state.current_ros_process.kill()
                global_state.current_ros_process.wait(timeout=2)
        except ProcessLookupError:
            logger.info("LIDAR process already terminated")
        except Exception as e:
            logger.error(f"Error stopping LIDAR process: {e}")
            # Try force kill as last resort
            try:
                global_state.current_ros_process.kill()
            except:
                pass
        finally:
            global_state.current_ros_process = None

@app.post("/stop")
async def stop_lidar(api_key: str = Depends(verify_api_key)):
    """Stop current lidar process"""
    async with global_state.lock:
        if global_state.current_ros_process:
            await stop_lidar_internal()
            logger.info("LIDAR stopped via API")
            return {"status": "success", "message": "Lidar stopped"}
        
        return {"status": "info", "message": "No lidar running"}

@app.get("/status")
async def get_status(api_key: str = Depends(verify_api_key)):
    """Get current lidar status"""
    return {
        "is_running": global_state.current_ros_process is not None,
        "pid": global_state.current_ros_process.pid if global_state.current_ros_process else None,
        "buffer_size": len(global_state.scan_data_buffer),
        "websocket_clients": len(global_state.websocket_clients),
        "timestamp": datetime.now().isoformat()
    }

@app.get("/models")
async def get_available_models():
    """List available lidar models - no auth needed for read-only data"""
    models = [
        {"id": "a1", "name": "RPLIDAR A1", "baudrate": 115200},
        {"id": "a2m7", "name": "RPLIDAR A2M7", "baudrate": 256000},
        {"id": "a2m8", "name": "RPLIDAR A2M8", "baudrate": 115200},
        {"id": "a2m12", "name": "RPLIDAR A2M12", "baudrate": 256000},
        {"id": "a3", "name": "RPLIDAR A3", "baudrate": 256000},
        {"id": "s1", "name": "RPLIDAR S1", "baudrate": 256000},
        {"id": "s2", "name": "RPLIDAR S2", "baudrate": 1000000},
        {"id": "s3", "name": "RPLIDAR S3", "baudrate": 1000000},
        {"id": "c1", "name": "RPLIDAR C1", "baudrate": 460800},
        {"id": "t1", "name": "RPLIDAR T1 (UDP)", "baudrate": None}
    ]
    return {"models": models, "count": len(models)}

@app.get("/health")
async def health_check():
    """Health check endpoint - no auth needed"""
    return {
        "status": "healthy",
        "timestamp": datetime.now().isoformat(),
        "version": "2.0.0"
    }

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket for real-time data streaming with proper connection management"""
    try:
        await websocket.accept()
        global_state.websocket_clients.add(websocket)
        client_id = id(websocket)
        logger.info(f"WebSocket client {client_id} connected. Total clients: {len(global_state.websocket_clients)}")
        
        # Send initial status
        await websocket.send_json({
            "type": "connection",
            "status": "connected",
            "timestamp": datetime.now().isoformat(),
            "buffer_size": len(global_state.scan_data_buffer)
        })
        
        # Keep connection alive and handle client messages
        while True:
            try:
                # Wait for ping or close
                message = await websocket.receive_text()
                if message == "ping":
                    await websocket.send_text("pong")
            except Exception:
                # Connection closed or error
                break
                
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
    finally:
        global_state.websocket_clients.discard(websocket)
        logger.info(f"WebSocket client {client_id} disconnected. Remaining clients: {len(global_state.websocket_clients)}")

def run_ros_node():
    """Run ROS2 node in separate thread with proper error handling"""
    try:
        rclpy.init()
        global_state.ros_node = LidarControlNode()
        logger.info("Starting ROS2 node spin")
        rclpy.spin(global_state.ros_node)
    except Exception as e:
        logger.error(f"Error in ROS2 node: {e}")
    finally:
        if global_state.ros_node:
            global_state.ros_node.destroy_node()
        try:
            rclpy.shutdown()
        except:
            pass
        logger.info("ROS2 node shutdown")

if __name__ == "__main__":
    logger.info(f"Starting LIDAR Control API v2.0.0")
    logger.info(f"API Key: {API_KEY[:8]}...{API_KEY[-4:]}")
    logger.info(f"Allowed CORS origins: {ALLOWED_ORIGINS}")
    
    # Start FastAPI server with security headers
    uvicorn.run(
        app, 
        host="0.0.0.0", 
        port=8080,
        log_level="info",
        access_log=True
    )