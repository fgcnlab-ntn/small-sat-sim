function satRender(configFile)
% Generate satellite positions using the shared JSON configuration.
% satRender() or satRender("path/to/scenario_config.json")
if nargin == 0
    config = loadScenarioConfig();
else
    config = loadScenarioConfig(configFile);
end
satConfig = config.satellite;
startTime = config.startTime;
stopTime = config.stopTime;
sampleTime = satConfig.sample_seconds;
altitude = satConfig.altitude_km;
inclination = satConfig.inclination_deg;
total_sat = satConfig.total_satellites;
total_plane = satConfig.orbital_planes;
phase = satConfig.phasing;
constellation_type = satConfig.constellation_type;
enableViewer = satConfig.enable_viewer;
fastMode = satConfig.fast_mode;

sc = satelliteScenario(startTime,stopTime,sampleTime);
if enableViewer
    satelliteScenarioViewer(sc);
end

RE = 6371; % earth radius (km)

if strcmp(constellation_type, 'WalkerDelta')
    sat = walkerDelta(sc, (RE + altitude) * 1000, inclination, total_sat, total_plane, phase, Name="Sat");
elseif strcmp(constellation_type, 'WalkerStar')
    sat = walkerStar(sc, (RE + altitude) * 1000, inclination, total_sat, total_plane, phase, Name="Sat");
end

outputFile = satConfig.output_file;
outputDir = fileparts(outputFile);
if ~isfolder(outputDir)
    mkdir(outputDir);
end

fd = fopen(outputFile,'w');
if fd == -1
    error('satRender:FileOpenFailed', 'Unable to open output file: %s', outputFile);
end

fileCleanup = onCleanup(@() fclose(fd));

if fastMode
    fprintf(fd, "time_sec,node_id,x_ecef_m,y_ecef_m,z_ecef_m\n");
else
    % states returns position in meters and velocity in meters per second.
    fprintf(fd, "time_sec,node_id,x_eci_m,y_eci_m,z_eci_m,vx_eci_mps,vy_eci_mps,vz_eci_mps,x_ecef_m,y_ecef_m,z_ecef_m,vx_ecef_mps,vy_ecef_mps,vz_ecef_mps\n");
end

satCount = length(sat);
nodeIds = (0:satCount-1)';
if fastMode
    lineFormat = "%d,%d,%.6f,%.6f,%.6f\n";
else
    lineFormat = "%d,%d,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f\n";
end

for t = startTime:seconds(sampleTime):stopTime
    if fastMode
        pos_ecef = states(sat, t, "CoordinateFrame", "ecef");
    else
        [pos_eci, v_eci] = states(sat, t, "CoordinateFrame", "inertial");
        [pos_ecef, v_ecef] = states(sat, t, "CoordinateFrame", "ecef");
    end

    % Export elapsed seconds so a Mininet scheduler can use this value
    % directly without parsing MATLAB datetime values.
    time_sec = round(seconds(t - startTime));

    % states may return 3-D arrays (e.g., 3 x N x 1); reshape to N x 3.
    posEcef2d = reshape(pos_ecef, 3, [])';

    timeColumn = repmat(time_sec, satCount, 1);
    if fastMode
        writeBlock = [timeColumn, nodeIds, posEcef2d]';
    else
        posEci2d = reshape(pos_eci, 3, [])';
        vEci2d = reshape(v_eci, 3, [])';
        vEcef2d = reshape(v_ecef, 3, [])';
        writeBlock = [timeColumn, nodeIds, posEci2d, vEci2d, posEcef2d, vEcef2d]';
    end
    fprintf(fd, lineFormat, writeBlock);
end

clear fileCleanup
fprintf("Wrote satellite coordinates to %s\n", outputFile);
end
