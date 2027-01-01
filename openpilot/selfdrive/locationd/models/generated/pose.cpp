#include "pose.h"

namespace {
#define DIM 18
#define EDIM 18
#define MEDIM 18
typedef void (*Hfun)(double *, double *, double *);
const static double MAHA_THRESH_4 = 7.814727903251177;
const static double MAHA_THRESH_10 = 7.814727903251177;
const static double MAHA_THRESH_13 = 7.814727903251177;
const static double MAHA_THRESH_14 = 7.814727903251177;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_3794781474565944767) {
   out_3794781474565944767[0] = delta_x[0] + nom_x[0];
   out_3794781474565944767[1] = delta_x[1] + nom_x[1];
   out_3794781474565944767[2] = delta_x[2] + nom_x[2];
   out_3794781474565944767[3] = delta_x[3] + nom_x[3];
   out_3794781474565944767[4] = delta_x[4] + nom_x[4];
   out_3794781474565944767[5] = delta_x[5] + nom_x[5];
   out_3794781474565944767[6] = delta_x[6] + nom_x[6];
   out_3794781474565944767[7] = delta_x[7] + nom_x[7];
   out_3794781474565944767[8] = delta_x[8] + nom_x[8];
   out_3794781474565944767[9] = delta_x[9] + nom_x[9];
   out_3794781474565944767[10] = delta_x[10] + nom_x[10];
   out_3794781474565944767[11] = delta_x[11] + nom_x[11];
   out_3794781474565944767[12] = delta_x[12] + nom_x[12];
   out_3794781474565944767[13] = delta_x[13] + nom_x[13];
   out_3794781474565944767[14] = delta_x[14] + nom_x[14];
   out_3794781474565944767[15] = delta_x[15] + nom_x[15];
   out_3794781474565944767[16] = delta_x[16] + nom_x[16];
   out_3794781474565944767[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_1785526752181265949) {
   out_1785526752181265949[0] = -nom_x[0] + true_x[0];
   out_1785526752181265949[1] = -nom_x[1] + true_x[1];
   out_1785526752181265949[2] = -nom_x[2] + true_x[2];
   out_1785526752181265949[3] = -nom_x[3] + true_x[3];
   out_1785526752181265949[4] = -nom_x[4] + true_x[4];
   out_1785526752181265949[5] = -nom_x[5] + true_x[5];
   out_1785526752181265949[6] = -nom_x[6] + true_x[6];
   out_1785526752181265949[7] = -nom_x[7] + true_x[7];
   out_1785526752181265949[8] = -nom_x[8] + true_x[8];
   out_1785526752181265949[9] = -nom_x[9] + true_x[9];
   out_1785526752181265949[10] = -nom_x[10] + true_x[10];
   out_1785526752181265949[11] = -nom_x[11] + true_x[11];
   out_1785526752181265949[12] = -nom_x[12] + true_x[12];
   out_1785526752181265949[13] = -nom_x[13] + true_x[13];
   out_1785526752181265949[14] = -nom_x[14] + true_x[14];
   out_1785526752181265949[15] = -nom_x[15] + true_x[15];
   out_1785526752181265949[16] = -nom_x[16] + true_x[16];
   out_1785526752181265949[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_364563542344153911) {
   out_364563542344153911[0] = 1.0;
   out_364563542344153911[1] = 0.0;
   out_364563542344153911[2] = 0.0;
   out_364563542344153911[3] = 0.0;
   out_364563542344153911[4] = 0.0;
   out_364563542344153911[5] = 0.0;
   out_364563542344153911[6] = 0.0;
   out_364563542344153911[7] = 0.0;
   out_364563542344153911[8] = 0.0;
   out_364563542344153911[9] = 0.0;
   out_364563542344153911[10] = 0.0;
   out_364563542344153911[11] = 0.0;
   out_364563542344153911[12] = 0.0;
   out_364563542344153911[13] = 0.0;
   out_364563542344153911[14] = 0.0;
   out_364563542344153911[15] = 0.0;
   out_364563542344153911[16] = 0.0;
   out_364563542344153911[17] = 0.0;
   out_364563542344153911[18] = 0.0;
   out_364563542344153911[19] = 1.0;
   out_364563542344153911[20] = 0.0;
   out_364563542344153911[21] = 0.0;
   out_364563542344153911[22] = 0.0;
   out_364563542344153911[23] = 0.0;
   out_364563542344153911[24] = 0.0;
   out_364563542344153911[25] = 0.0;
   out_364563542344153911[26] = 0.0;
   out_364563542344153911[27] = 0.0;
   out_364563542344153911[28] = 0.0;
   out_364563542344153911[29] = 0.0;
   out_364563542344153911[30] = 0.0;
   out_364563542344153911[31] = 0.0;
   out_364563542344153911[32] = 0.0;
   out_364563542344153911[33] = 0.0;
   out_364563542344153911[34] = 0.0;
   out_364563542344153911[35] = 0.0;
   out_364563542344153911[36] = 0.0;
   out_364563542344153911[37] = 0.0;
   out_364563542344153911[38] = 1.0;
   out_364563542344153911[39] = 0.0;
   out_364563542344153911[40] = 0.0;
   out_364563542344153911[41] = 0.0;
   out_364563542344153911[42] = 0.0;
   out_364563542344153911[43] = 0.0;
   out_364563542344153911[44] = 0.0;
   out_364563542344153911[45] = 0.0;
   out_364563542344153911[46] = 0.0;
   out_364563542344153911[47] = 0.0;
   out_364563542344153911[48] = 0.0;
   out_364563542344153911[49] = 0.0;
   out_364563542344153911[50] = 0.0;
   out_364563542344153911[51] = 0.0;
   out_364563542344153911[52] = 0.0;
   out_364563542344153911[53] = 0.0;
   out_364563542344153911[54] = 0.0;
   out_364563542344153911[55] = 0.0;
   out_364563542344153911[56] = 0.0;
   out_364563542344153911[57] = 1.0;
   out_364563542344153911[58] = 0.0;
   out_364563542344153911[59] = 0.0;
   out_364563542344153911[60] = 0.0;
   out_364563542344153911[61] = 0.0;
   out_364563542344153911[62] = 0.0;
   out_364563542344153911[63] = 0.0;
   out_364563542344153911[64] = 0.0;
   out_364563542344153911[65] = 0.0;
   out_364563542344153911[66] = 0.0;
   out_364563542344153911[67] = 0.0;
   out_364563542344153911[68] = 0.0;
   out_364563542344153911[69] = 0.0;
   out_364563542344153911[70] = 0.0;
   out_364563542344153911[71] = 0.0;
   out_364563542344153911[72] = 0.0;
   out_364563542344153911[73] = 0.0;
   out_364563542344153911[74] = 0.0;
   out_364563542344153911[75] = 0.0;
   out_364563542344153911[76] = 1.0;
   out_364563542344153911[77] = 0.0;
   out_364563542344153911[78] = 0.0;
   out_364563542344153911[79] = 0.0;
   out_364563542344153911[80] = 0.0;
   out_364563542344153911[81] = 0.0;
   out_364563542344153911[82] = 0.0;
   out_364563542344153911[83] = 0.0;
   out_364563542344153911[84] = 0.0;
   out_364563542344153911[85] = 0.0;
   out_364563542344153911[86] = 0.0;
   out_364563542344153911[87] = 0.0;
   out_364563542344153911[88] = 0.0;
   out_364563542344153911[89] = 0.0;
   out_364563542344153911[90] = 0.0;
   out_364563542344153911[91] = 0.0;
   out_364563542344153911[92] = 0.0;
   out_364563542344153911[93] = 0.0;
   out_364563542344153911[94] = 0.0;
   out_364563542344153911[95] = 1.0;
   out_364563542344153911[96] = 0.0;
   out_364563542344153911[97] = 0.0;
   out_364563542344153911[98] = 0.0;
   out_364563542344153911[99] = 0.0;
   out_364563542344153911[100] = 0.0;
   out_364563542344153911[101] = 0.0;
   out_364563542344153911[102] = 0.0;
   out_364563542344153911[103] = 0.0;
   out_364563542344153911[104] = 0.0;
   out_364563542344153911[105] = 0.0;
   out_364563542344153911[106] = 0.0;
   out_364563542344153911[107] = 0.0;
   out_364563542344153911[108] = 0.0;
   out_364563542344153911[109] = 0.0;
   out_364563542344153911[110] = 0.0;
   out_364563542344153911[111] = 0.0;
   out_364563542344153911[112] = 0.0;
   out_364563542344153911[113] = 0.0;
   out_364563542344153911[114] = 1.0;
   out_364563542344153911[115] = 0.0;
   out_364563542344153911[116] = 0.0;
   out_364563542344153911[117] = 0.0;
   out_364563542344153911[118] = 0.0;
   out_364563542344153911[119] = 0.0;
   out_364563542344153911[120] = 0.0;
   out_364563542344153911[121] = 0.0;
   out_364563542344153911[122] = 0.0;
   out_364563542344153911[123] = 0.0;
   out_364563542344153911[124] = 0.0;
   out_364563542344153911[125] = 0.0;
   out_364563542344153911[126] = 0.0;
   out_364563542344153911[127] = 0.0;
   out_364563542344153911[128] = 0.0;
   out_364563542344153911[129] = 0.0;
   out_364563542344153911[130] = 0.0;
   out_364563542344153911[131] = 0.0;
   out_364563542344153911[132] = 0.0;
   out_364563542344153911[133] = 1.0;
   out_364563542344153911[134] = 0.0;
   out_364563542344153911[135] = 0.0;
   out_364563542344153911[136] = 0.0;
   out_364563542344153911[137] = 0.0;
   out_364563542344153911[138] = 0.0;
   out_364563542344153911[139] = 0.0;
   out_364563542344153911[140] = 0.0;
   out_364563542344153911[141] = 0.0;
   out_364563542344153911[142] = 0.0;
   out_364563542344153911[143] = 0.0;
   out_364563542344153911[144] = 0.0;
   out_364563542344153911[145] = 0.0;
   out_364563542344153911[146] = 0.0;
   out_364563542344153911[147] = 0.0;
   out_364563542344153911[148] = 0.0;
   out_364563542344153911[149] = 0.0;
   out_364563542344153911[150] = 0.0;
   out_364563542344153911[151] = 0.0;
   out_364563542344153911[152] = 1.0;
   out_364563542344153911[153] = 0.0;
   out_364563542344153911[154] = 0.0;
   out_364563542344153911[155] = 0.0;
   out_364563542344153911[156] = 0.0;
   out_364563542344153911[157] = 0.0;
   out_364563542344153911[158] = 0.0;
   out_364563542344153911[159] = 0.0;
   out_364563542344153911[160] = 0.0;
   out_364563542344153911[161] = 0.0;
   out_364563542344153911[162] = 0.0;
   out_364563542344153911[163] = 0.0;
   out_364563542344153911[164] = 0.0;
   out_364563542344153911[165] = 0.0;
   out_364563542344153911[166] = 0.0;
   out_364563542344153911[167] = 0.0;
   out_364563542344153911[168] = 0.0;
   out_364563542344153911[169] = 0.0;
   out_364563542344153911[170] = 0.0;
   out_364563542344153911[171] = 1.0;
   out_364563542344153911[172] = 0.0;
   out_364563542344153911[173] = 0.0;
   out_364563542344153911[174] = 0.0;
   out_364563542344153911[175] = 0.0;
   out_364563542344153911[176] = 0.0;
   out_364563542344153911[177] = 0.0;
   out_364563542344153911[178] = 0.0;
   out_364563542344153911[179] = 0.0;
   out_364563542344153911[180] = 0.0;
   out_364563542344153911[181] = 0.0;
   out_364563542344153911[182] = 0.0;
   out_364563542344153911[183] = 0.0;
   out_364563542344153911[184] = 0.0;
   out_364563542344153911[185] = 0.0;
   out_364563542344153911[186] = 0.0;
   out_364563542344153911[187] = 0.0;
   out_364563542344153911[188] = 0.0;
   out_364563542344153911[189] = 0.0;
   out_364563542344153911[190] = 1.0;
   out_364563542344153911[191] = 0.0;
   out_364563542344153911[192] = 0.0;
   out_364563542344153911[193] = 0.0;
   out_364563542344153911[194] = 0.0;
   out_364563542344153911[195] = 0.0;
   out_364563542344153911[196] = 0.0;
   out_364563542344153911[197] = 0.0;
   out_364563542344153911[198] = 0.0;
   out_364563542344153911[199] = 0.0;
   out_364563542344153911[200] = 0.0;
   out_364563542344153911[201] = 0.0;
   out_364563542344153911[202] = 0.0;
   out_364563542344153911[203] = 0.0;
   out_364563542344153911[204] = 0.0;
   out_364563542344153911[205] = 0.0;
   out_364563542344153911[206] = 0.0;
   out_364563542344153911[207] = 0.0;
   out_364563542344153911[208] = 0.0;
   out_364563542344153911[209] = 1.0;
   out_364563542344153911[210] = 0.0;
   out_364563542344153911[211] = 0.0;
   out_364563542344153911[212] = 0.0;
   out_364563542344153911[213] = 0.0;
   out_364563542344153911[214] = 0.0;
   out_364563542344153911[215] = 0.0;
   out_364563542344153911[216] = 0.0;
   out_364563542344153911[217] = 0.0;
   out_364563542344153911[218] = 0.0;
   out_364563542344153911[219] = 0.0;
   out_364563542344153911[220] = 0.0;
   out_364563542344153911[221] = 0.0;
   out_364563542344153911[222] = 0.0;
   out_364563542344153911[223] = 0.0;
   out_364563542344153911[224] = 0.0;
   out_364563542344153911[225] = 0.0;
   out_364563542344153911[226] = 0.0;
   out_364563542344153911[227] = 0.0;
   out_364563542344153911[228] = 1.0;
   out_364563542344153911[229] = 0.0;
   out_364563542344153911[230] = 0.0;
   out_364563542344153911[231] = 0.0;
   out_364563542344153911[232] = 0.0;
   out_364563542344153911[233] = 0.0;
   out_364563542344153911[234] = 0.0;
   out_364563542344153911[235] = 0.0;
   out_364563542344153911[236] = 0.0;
   out_364563542344153911[237] = 0.0;
   out_364563542344153911[238] = 0.0;
   out_364563542344153911[239] = 0.0;
   out_364563542344153911[240] = 0.0;
   out_364563542344153911[241] = 0.0;
   out_364563542344153911[242] = 0.0;
   out_364563542344153911[243] = 0.0;
   out_364563542344153911[244] = 0.0;
   out_364563542344153911[245] = 0.0;
   out_364563542344153911[246] = 0.0;
   out_364563542344153911[247] = 1.0;
   out_364563542344153911[248] = 0.0;
   out_364563542344153911[249] = 0.0;
   out_364563542344153911[250] = 0.0;
   out_364563542344153911[251] = 0.0;
   out_364563542344153911[252] = 0.0;
   out_364563542344153911[253] = 0.0;
   out_364563542344153911[254] = 0.0;
   out_364563542344153911[255] = 0.0;
   out_364563542344153911[256] = 0.0;
   out_364563542344153911[257] = 0.0;
   out_364563542344153911[258] = 0.0;
   out_364563542344153911[259] = 0.0;
   out_364563542344153911[260] = 0.0;
   out_364563542344153911[261] = 0.0;
   out_364563542344153911[262] = 0.0;
   out_364563542344153911[263] = 0.0;
   out_364563542344153911[264] = 0.0;
   out_364563542344153911[265] = 0.0;
   out_364563542344153911[266] = 1.0;
   out_364563542344153911[267] = 0.0;
   out_364563542344153911[268] = 0.0;
   out_364563542344153911[269] = 0.0;
   out_364563542344153911[270] = 0.0;
   out_364563542344153911[271] = 0.0;
   out_364563542344153911[272] = 0.0;
   out_364563542344153911[273] = 0.0;
   out_364563542344153911[274] = 0.0;
   out_364563542344153911[275] = 0.0;
   out_364563542344153911[276] = 0.0;
   out_364563542344153911[277] = 0.0;
   out_364563542344153911[278] = 0.0;
   out_364563542344153911[279] = 0.0;
   out_364563542344153911[280] = 0.0;
   out_364563542344153911[281] = 0.0;
   out_364563542344153911[282] = 0.0;
   out_364563542344153911[283] = 0.0;
   out_364563542344153911[284] = 0.0;
   out_364563542344153911[285] = 1.0;
   out_364563542344153911[286] = 0.0;
   out_364563542344153911[287] = 0.0;
   out_364563542344153911[288] = 0.0;
   out_364563542344153911[289] = 0.0;
   out_364563542344153911[290] = 0.0;
   out_364563542344153911[291] = 0.0;
   out_364563542344153911[292] = 0.0;
   out_364563542344153911[293] = 0.0;
   out_364563542344153911[294] = 0.0;
   out_364563542344153911[295] = 0.0;
   out_364563542344153911[296] = 0.0;
   out_364563542344153911[297] = 0.0;
   out_364563542344153911[298] = 0.0;
   out_364563542344153911[299] = 0.0;
   out_364563542344153911[300] = 0.0;
   out_364563542344153911[301] = 0.0;
   out_364563542344153911[302] = 0.0;
   out_364563542344153911[303] = 0.0;
   out_364563542344153911[304] = 1.0;
   out_364563542344153911[305] = 0.0;
   out_364563542344153911[306] = 0.0;
   out_364563542344153911[307] = 0.0;
   out_364563542344153911[308] = 0.0;
   out_364563542344153911[309] = 0.0;
   out_364563542344153911[310] = 0.0;
   out_364563542344153911[311] = 0.0;
   out_364563542344153911[312] = 0.0;
   out_364563542344153911[313] = 0.0;
   out_364563542344153911[314] = 0.0;
   out_364563542344153911[315] = 0.0;
   out_364563542344153911[316] = 0.0;
   out_364563542344153911[317] = 0.0;
   out_364563542344153911[318] = 0.0;
   out_364563542344153911[319] = 0.0;
   out_364563542344153911[320] = 0.0;
   out_364563542344153911[321] = 0.0;
   out_364563542344153911[322] = 0.0;
   out_364563542344153911[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_8524661368086289470) {
   out_8524661368086289470[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_8524661368086289470[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_8524661368086289470[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_8524661368086289470[3] = dt*state[12] + state[3];
   out_8524661368086289470[4] = dt*state[13] + state[4];
   out_8524661368086289470[5] = dt*state[14] + state[5];
   out_8524661368086289470[6] = state[6];
   out_8524661368086289470[7] = state[7];
   out_8524661368086289470[8] = state[8];
   out_8524661368086289470[9] = state[9];
   out_8524661368086289470[10] = state[10];
   out_8524661368086289470[11] = state[11];
   out_8524661368086289470[12] = state[12];
   out_8524661368086289470[13] = state[13];
   out_8524661368086289470[14] = state[14];
   out_8524661368086289470[15] = state[15];
   out_8524661368086289470[16] = state[16];
   out_8524661368086289470[17] = state[17];
}
void F_fun(double *state, double dt, double *out_8641605173645304551) {
   out_8641605173645304551[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8641605173645304551[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8641605173645304551[2] = 0;
   out_8641605173645304551[3] = 0;
   out_8641605173645304551[4] = 0;
   out_8641605173645304551[5] = 0;
   out_8641605173645304551[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8641605173645304551[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8641605173645304551[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_8641605173645304551[9] = 0;
   out_8641605173645304551[10] = 0;
   out_8641605173645304551[11] = 0;
   out_8641605173645304551[12] = 0;
   out_8641605173645304551[13] = 0;
   out_8641605173645304551[14] = 0;
   out_8641605173645304551[15] = 0;
   out_8641605173645304551[16] = 0;
   out_8641605173645304551[17] = 0;
   out_8641605173645304551[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8641605173645304551[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8641605173645304551[20] = 0;
   out_8641605173645304551[21] = 0;
   out_8641605173645304551[22] = 0;
   out_8641605173645304551[23] = 0;
   out_8641605173645304551[24] = 0;
   out_8641605173645304551[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8641605173645304551[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_8641605173645304551[27] = 0;
   out_8641605173645304551[28] = 0;
   out_8641605173645304551[29] = 0;
   out_8641605173645304551[30] = 0;
   out_8641605173645304551[31] = 0;
   out_8641605173645304551[32] = 0;
   out_8641605173645304551[33] = 0;
   out_8641605173645304551[34] = 0;
   out_8641605173645304551[35] = 0;
   out_8641605173645304551[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8641605173645304551[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8641605173645304551[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8641605173645304551[39] = 0;
   out_8641605173645304551[40] = 0;
   out_8641605173645304551[41] = 0;
   out_8641605173645304551[42] = 0;
   out_8641605173645304551[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8641605173645304551[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_8641605173645304551[45] = 0;
   out_8641605173645304551[46] = 0;
   out_8641605173645304551[47] = 0;
   out_8641605173645304551[48] = 0;
   out_8641605173645304551[49] = 0;
   out_8641605173645304551[50] = 0;
   out_8641605173645304551[51] = 0;
   out_8641605173645304551[52] = 0;
   out_8641605173645304551[53] = 0;
   out_8641605173645304551[54] = 0;
   out_8641605173645304551[55] = 0;
   out_8641605173645304551[56] = 0;
   out_8641605173645304551[57] = 1;
   out_8641605173645304551[58] = 0;
   out_8641605173645304551[59] = 0;
   out_8641605173645304551[60] = 0;
   out_8641605173645304551[61] = 0;
   out_8641605173645304551[62] = 0;
   out_8641605173645304551[63] = 0;
   out_8641605173645304551[64] = 0;
   out_8641605173645304551[65] = 0;
   out_8641605173645304551[66] = dt;
   out_8641605173645304551[67] = 0;
   out_8641605173645304551[68] = 0;
   out_8641605173645304551[69] = 0;
   out_8641605173645304551[70] = 0;
   out_8641605173645304551[71] = 0;
   out_8641605173645304551[72] = 0;
   out_8641605173645304551[73] = 0;
   out_8641605173645304551[74] = 0;
   out_8641605173645304551[75] = 0;
   out_8641605173645304551[76] = 1;
   out_8641605173645304551[77] = 0;
   out_8641605173645304551[78] = 0;
   out_8641605173645304551[79] = 0;
   out_8641605173645304551[80] = 0;
   out_8641605173645304551[81] = 0;
   out_8641605173645304551[82] = 0;
   out_8641605173645304551[83] = 0;
   out_8641605173645304551[84] = 0;
   out_8641605173645304551[85] = dt;
   out_8641605173645304551[86] = 0;
   out_8641605173645304551[87] = 0;
   out_8641605173645304551[88] = 0;
   out_8641605173645304551[89] = 0;
   out_8641605173645304551[90] = 0;
   out_8641605173645304551[91] = 0;
   out_8641605173645304551[92] = 0;
   out_8641605173645304551[93] = 0;
   out_8641605173645304551[94] = 0;
   out_8641605173645304551[95] = 1;
   out_8641605173645304551[96] = 0;
   out_8641605173645304551[97] = 0;
   out_8641605173645304551[98] = 0;
   out_8641605173645304551[99] = 0;
   out_8641605173645304551[100] = 0;
   out_8641605173645304551[101] = 0;
   out_8641605173645304551[102] = 0;
   out_8641605173645304551[103] = 0;
   out_8641605173645304551[104] = dt;
   out_8641605173645304551[105] = 0;
   out_8641605173645304551[106] = 0;
   out_8641605173645304551[107] = 0;
   out_8641605173645304551[108] = 0;
   out_8641605173645304551[109] = 0;
   out_8641605173645304551[110] = 0;
   out_8641605173645304551[111] = 0;
   out_8641605173645304551[112] = 0;
   out_8641605173645304551[113] = 0;
   out_8641605173645304551[114] = 1;
   out_8641605173645304551[115] = 0;
   out_8641605173645304551[116] = 0;
   out_8641605173645304551[117] = 0;
   out_8641605173645304551[118] = 0;
   out_8641605173645304551[119] = 0;
   out_8641605173645304551[120] = 0;
   out_8641605173645304551[121] = 0;
   out_8641605173645304551[122] = 0;
   out_8641605173645304551[123] = 0;
   out_8641605173645304551[124] = 0;
   out_8641605173645304551[125] = 0;
   out_8641605173645304551[126] = 0;
   out_8641605173645304551[127] = 0;
   out_8641605173645304551[128] = 0;
   out_8641605173645304551[129] = 0;
   out_8641605173645304551[130] = 0;
   out_8641605173645304551[131] = 0;
   out_8641605173645304551[132] = 0;
   out_8641605173645304551[133] = 1;
   out_8641605173645304551[134] = 0;
   out_8641605173645304551[135] = 0;
   out_8641605173645304551[136] = 0;
   out_8641605173645304551[137] = 0;
   out_8641605173645304551[138] = 0;
   out_8641605173645304551[139] = 0;
   out_8641605173645304551[140] = 0;
   out_8641605173645304551[141] = 0;
   out_8641605173645304551[142] = 0;
   out_8641605173645304551[143] = 0;
   out_8641605173645304551[144] = 0;
   out_8641605173645304551[145] = 0;
   out_8641605173645304551[146] = 0;
   out_8641605173645304551[147] = 0;
   out_8641605173645304551[148] = 0;
   out_8641605173645304551[149] = 0;
   out_8641605173645304551[150] = 0;
   out_8641605173645304551[151] = 0;
   out_8641605173645304551[152] = 1;
   out_8641605173645304551[153] = 0;
   out_8641605173645304551[154] = 0;
   out_8641605173645304551[155] = 0;
   out_8641605173645304551[156] = 0;
   out_8641605173645304551[157] = 0;
   out_8641605173645304551[158] = 0;
   out_8641605173645304551[159] = 0;
   out_8641605173645304551[160] = 0;
   out_8641605173645304551[161] = 0;
   out_8641605173645304551[162] = 0;
   out_8641605173645304551[163] = 0;
   out_8641605173645304551[164] = 0;
   out_8641605173645304551[165] = 0;
   out_8641605173645304551[166] = 0;
   out_8641605173645304551[167] = 0;
   out_8641605173645304551[168] = 0;
   out_8641605173645304551[169] = 0;
   out_8641605173645304551[170] = 0;
   out_8641605173645304551[171] = 1;
   out_8641605173645304551[172] = 0;
   out_8641605173645304551[173] = 0;
   out_8641605173645304551[174] = 0;
   out_8641605173645304551[175] = 0;
   out_8641605173645304551[176] = 0;
   out_8641605173645304551[177] = 0;
   out_8641605173645304551[178] = 0;
   out_8641605173645304551[179] = 0;
   out_8641605173645304551[180] = 0;
   out_8641605173645304551[181] = 0;
   out_8641605173645304551[182] = 0;
   out_8641605173645304551[183] = 0;
   out_8641605173645304551[184] = 0;
   out_8641605173645304551[185] = 0;
   out_8641605173645304551[186] = 0;
   out_8641605173645304551[187] = 0;
   out_8641605173645304551[188] = 0;
   out_8641605173645304551[189] = 0;
   out_8641605173645304551[190] = 1;
   out_8641605173645304551[191] = 0;
   out_8641605173645304551[192] = 0;
   out_8641605173645304551[193] = 0;
   out_8641605173645304551[194] = 0;
   out_8641605173645304551[195] = 0;
   out_8641605173645304551[196] = 0;
   out_8641605173645304551[197] = 0;
   out_8641605173645304551[198] = 0;
   out_8641605173645304551[199] = 0;
   out_8641605173645304551[200] = 0;
   out_8641605173645304551[201] = 0;
   out_8641605173645304551[202] = 0;
   out_8641605173645304551[203] = 0;
   out_8641605173645304551[204] = 0;
   out_8641605173645304551[205] = 0;
   out_8641605173645304551[206] = 0;
   out_8641605173645304551[207] = 0;
   out_8641605173645304551[208] = 0;
   out_8641605173645304551[209] = 1;
   out_8641605173645304551[210] = 0;
   out_8641605173645304551[211] = 0;
   out_8641605173645304551[212] = 0;
   out_8641605173645304551[213] = 0;
   out_8641605173645304551[214] = 0;
   out_8641605173645304551[215] = 0;
   out_8641605173645304551[216] = 0;
   out_8641605173645304551[217] = 0;
   out_8641605173645304551[218] = 0;
   out_8641605173645304551[219] = 0;
   out_8641605173645304551[220] = 0;
   out_8641605173645304551[221] = 0;
   out_8641605173645304551[222] = 0;
   out_8641605173645304551[223] = 0;
   out_8641605173645304551[224] = 0;
   out_8641605173645304551[225] = 0;
   out_8641605173645304551[226] = 0;
   out_8641605173645304551[227] = 0;
   out_8641605173645304551[228] = 1;
   out_8641605173645304551[229] = 0;
   out_8641605173645304551[230] = 0;
   out_8641605173645304551[231] = 0;
   out_8641605173645304551[232] = 0;
   out_8641605173645304551[233] = 0;
   out_8641605173645304551[234] = 0;
   out_8641605173645304551[235] = 0;
   out_8641605173645304551[236] = 0;
   out_8641605173645304551[237] = 0;
   out_8641605173645304551[238] = 0;
   out_8641605173645304551[239] = 0;
   out_8641605173645304551[240] = 0;
   out_8641605173645304551[241] = 0;
   out_8641605173645304551[242] = 0;
   out_8641605173645304551[243] = 0;
   out_8641605173645304551[244] = 0;
   out_8641605173645304551[245] = 0;
   out_8641605173645304551[246] = 0;
   out_8641605173645304551[247] = 1;
   out_8641605173645304551[248] = 0;
   out_8641605173645304551[249] = 0;
   out_8641605173645304551[250] = 0;
   out_8641605173645304551[251] = 0;
   out_8641605173645304551[252] = 0;
   out_8641605173645304551[253] = 0;
   out_8641605173645304551[254] = 0;
   out_8641605173645304551[255] = 0;
   out_8641605173645304551[256] = 0;
   out_8641605173645304551[257] = 0;
   out_8641605173645304551[258] = 0;
   out_8641605173645304551[259] = 0;
   out_8641605173645304551[260] = 0;
   out_8641605173645304551[261] = 0;
   out_8641605173645304551[262] = 0;
   out_8641605173645304551[263] = 0;
   out_8641605173645304551[264] = 0;
   out_8641605173645304551[265] = 0;
   out_8641605173645304551[266] = 1;
   out_8641605173645304551[267] = 0;
   out_8641605173645304551[268] = 0;
   out_8641605173645304551[269] = 0;
   out_8641605173645304551[270] = 0;
   out_8641605173645304551[271] = 0;
   out_8641605173645304551[272] = 0;
   out_8641605173645304551[273] = 0;
   out_8641605173645304551[274] = 0;
   out_8641605173645304551[275] = 0;
   out_8641605173645304551[276] = 0;
   out_8641605173645304551[277] = 0;
   out_8641605173645304551[278] = 0;
   out_8641605173645304551[279] = 0;
   out_8641605173645304551[280] = 0;
   out_8641605173645304551[281] = 0;
   out_8641605173645304551[282] = 0;
   out_8641605173645304551[283] = 0;
   out_8641605173645304551[284] = 0;
   out_8641605173645304551[285] = 1;
   out_8641605173645304551[286] = 0;
   out_8641605173645304551[287] = 0;
   out_8641605173645304551[288] = 0;
   out_8641605173645304551[289] = 0;
   out_8641605173645304551[290] = 0;
   out_8641605173645304551[291] = 0;
   out_8641605173645304551[292] = 0;
   out_8641605173645304551[293] = 0;
   out_8641605173645304551[294] = 0;
   out_8641605173645304551[295] = 0;
   out_8641605173645304551[296] = 0;
   out_8641605173645304551[297] = 0;
   out_8641605173645304551[298] = 0;
   out_8641605173645304551[299] = 0;
   out_8641605173645304551[300] = 0;
   out_8641605173645304551[301] = 0;
   out_8641605173645304551[302] = 0;
   out_8641605173645304551[303] = 0;
   out_8641605173645304551[304] = 1;
   out_8641605173645304551[305] = 0;
   out_8641605173645304551[306] = 0;
   out_8641605173645304551[307] = 0;
   out_8641605173645304551[308] = 0;
   out_8641605173645304551[309] = 0;
   out_8641605173645304551[310] = 0;
   out_8641605173645304551[311] = 0;
   out_8641605173645304551[312] = 0;
   out_8641605173645304551[313] = 0;
   out_8641605173645304551[314] = 0;
   out_8641605173645304551[315] = 0;
   out_8641605173645304551[316] = 0;
   out_8641605173645304551[317] = 0;
   out_8641605173645304551[318] = 0;
   out_8641605173645304551[319] = 0;
   out_8641605173645304551[320] = 0;
   out_8641605173645304551[321] = 0;
   out_8641605173645304551[322] = 0;
   out_8641605173645304551[323] = 1;
}
void h_4(double *state, double *unused, double *out_7802382592024468099) {
   out_7802382592024468099[0] = state[6] + state[9];
   out_7802382592024468099[1] = state[7] + state[10];
   out_7802382592024468099[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_3564973443445623935) {
   out_3564973443445623935[0] = 0;
   out_3564973443445623935[1] = 0;
   out_3564973443445623935[2] = 0;
   out_3564973443445623935[3] = 0;
   out_3564973443445623935[4] = 0;
   out_3564973443445623935[5] = 0;
   out_3564973443445623935[6] = 1;
   out_3564973443445623935[7] = 0;
   out_3564973443445623935[8] = 0;
   out_3564973443445623935[9] = 1;
   out_3564973443445623935[10] = 0;
   out_3564973443445623935[11] = 0;
   out_3564973443445623935[12] = 0;
   out_3564973443445623935[13] = 0;
   out_3564973443445623935[14] = 0;
   out_3564973443445623935[15] = 0;
   out_3564973443445623935[16] = 0;
   out_3564973443445623935[17] = 0;
   out_3564973443445623935[18] = 0;
   out_3564973443445623935[19] = 0;
   out_3564973443445623935[20] = 0;
   out_3564973443445623935[21] = 0;
   out_3564973443445623935[22] = 0;
   out_3564973443445623935[23] = 0;
   out_3564973443445623935[24] = 0;
   out_3564973443445623935[25] = 1;
   out_3564973443445623935[26] = 0;
   out_3564973443445623935[27] = 0;
   out_3564973443445623935[28] = 1;
   out_3564973443445623935[29] = 0;
   out_3564973443445623935[30] = 0;
   out_3564973443445623935[31] = 0;
   out_3564973443445623935[32] = 0;
   out_3564973443445623935[33] = 0;
   out_3564973443445623935[34] = 0;
   out_3564973443445623935[35] = 0;
   out_3564973443445623935[36] = 0;
   out_3564973443445623935[37] = 0;
   out_3564973443445623935[38] = 0;
   out_3564973443445623935[39] = 0;
   out_3564973443445623935[40] = 0;
   out_3564973443445623935[41] = 0;
   out_3564973443445623935[42] = 0;
   out_3564973443445623935[43] = 0;
   out_3564973443445623935[44] = 1;
   out_3564973443445623935[45] = 0;
   out_3564973443445623935[46] = 0;
   out_3564973443445623935[47] = 1;
   out_3564973443445623935[48] = 0;
   out_3564973443445623935[49] = 0;
   out_3564973443445623935[50] = 0;
   out_3564973443445623935[51] = 0;
   out_3564973443445623935[52] = 0;
   out_3564973443445623935[53] = 0;
}
void h_10(double *state, double *unused, double *out_7977735798628373704) {
   out_7977735798628373704[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_7977735798628373704[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_7977735798628373704[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_43825889513204844) {
   out_43825889513204844[0] = 0;
   out_43825889513204844[1] = 9.8100000000000005*cos(state[1]);
   out_43825889513204844[2] = 0;
   out_43825889513204844[3] = 0;
   out_43825889513204844[4] = -state[8];
   out_43825889513204844[5] = state[7];
   out_43825889513204844[6] = 0;
   out_43825889513204844[7] = state[5];
   out_43825889513204844[8] = -state[4];
   out_43825889513204844[9] = 0;
   out_43825889513204844[10] = 0;
   out_43825889513204844[11] = 0;
   out_43825889513204844[12] = 1;
   out_43825889513204844[13] = 0;
   out_43825889513204844[14] = 0;
   out_43825889513204844[15] = 1;
   out_43825889513204844[16] = 0;
   out_43825889513204844[17] = 0;
   out_43825889513204844[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_43825889513204844[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_43825889513204844[20] = 0;
   out_43825889513204844[21] = state[8];
   out_43825889513204844[22] = 0;
   out_43825889513204844[23] = -state[6];
   out_43825889513204844[24] = -state[5];
   out_43825889513204844[25] = 0;
   out_43825889513204844[26] = state[3];
   out_43825889513204844[27] = 0;
   out_43825889513204844[28] = 0;
   out_43825889513204844[29] = 0;
   out_43825889513204844[30] = 0;
   out_43825889513204844[31] = 1;
   out_43825889513204844[32] = 0;
   out_43825889513204844[33] = 0;
   out_43825889513204844[34] = 1;
   out_43825889513204844[35] = 0;
   out_43825889513204844[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_43825889513204844[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_43825889513204844[38] = 0;
   out_43825889513204844[39] = -state[7];
   out_43825889513204844[40] = state[6];
   out_43825889513204844[41] = 0;
   out_43825889513204844[42] = state[4];
   out_43825889513204844[43] = -state[3];
   out_43825889513204844[44] = 0;
   out_43825889513204844[45] = 0;
   out_43825889513204844[46] = 0;
   out_43825889513204844[47] = 0;
   out_43825889513204844[48] = 0;
   out_43825889513204844[49] = 0;
   out_43825889513204844[50] = 1;
   out_43825889513204844[51] = 0;
   out_43825889513204844[52] = 0;
   out_43825889513204844[53] = 1;
}
void h_13(double *state, double *unused, double *out_7781571764948341823) {
   out_7781571764948341823[0] = state[3];
   out_7781571764948341823[1] = state[4];
   out_7781571764948341823[2] = state[5];
}
void H_13(double *state, double *unused, double *out_4045657764871076994) {
   out_4045657764871076994[0] = 0;
   out_4045657764871076994[1] = 0;
   out_4045657764871076994[2] = 0;
   out_4045657764871076994[3] = 1;
   out_4045657764871076994[4] = 0;
   out_4045657764871076994[5] = 0;
   out_4045657764871076994[6] = 0;
   out_4045657764871076994[7] = 0;
   out_4045657764871076994[8] = 0;
   out_4045657764871076994[9] = 0;
   out_4045657764871076994[10] = 0;
   out_4045657764871076994[11] = 0;
   out_4045657764871076994[12] = 0;
   out_4045657764871076994[13] = 0;
   out_4045657764871076994[14] = 0;
   out_4045657764871076994[15] = 0;
   out_4045657764871076994[16] = 0;
   out_4045657764871076994[17] = 0;
   out_4045657764871076994[18] = 0;
   out_4045657764871076994[19] = 0;
   out_4045657764871076994[20] = 0;
   out_4045657764871076994[21] = 0;
   out_4045657764871076994[22] = 1;
   out_4045657764871076994[23] = 0;
   out_4045657764871076994[24] = 0;
   out_4045657764871076994[25] = 0;
   out_4045657764871076994[26] = 0;
   out_4045657764871076994[27] = 0;
   out_4045657764871076994[28] = 0;
   out_4045657764871076994[29] = 0;
   out_4045657764871076994[30] = 0;
   out_4045657764871076994[31] = 0;
   out_4045657764871076994[32] = 0;
   out_4045657764871076994[33] = 0;
   out_4045657764871076994[34] = 0;
   out_4045657764871076994[35] = 0;
   out_4045657764871076994[36] = 0;
   out_4045657764871076994[37] = 0;
   out_4045657764871076994[38] = 0;
   out_4045657764871076994[39] = 0;
   out_4045657764871076994[40] = 0;
   out_4045657764871076994[41] = 1;
   out_4045657764871076994[42] = 0;
   out_4045657764871076994[43] = 0;
   out_4045657764871076994[44] = 0;
   out_4045657764871076994[45] = 0;
   out_4045657764871076994[46] = 0;
   out_4045657764871076994[47] = 0;
   out_4045657764871076994[48] = 0;
   out_4045657764871076994[49] = 0;
   out_4045657764871076994[50] = 0;
   out_4045657764871076994[51] = 0;
   out_4045657764871076994[52] = 0;
   out_4045657764871076994[53] = 0;
}
void h_14(double *state, double *unused, double *out_3902972318405678536) {
   out_3902972318405678536[0] = state[6];
   out_3902972318405678536[1] = state[7];
   out_3902972318405678536[2] = state[8];
}
void H_14(double *state, double *unused, double *out_6647761875740996231) {
   out_6647761875740996231[0] = 0;
   out_6647761875740996231[1] = 0;
   out_6647761875740996231[2] = 0;
   out_6647761875740996231[3] = 0;
   out_6647761875740996231[4] = 0;
   out_6647761875740996231[5] = 0;
   out_6647761875740996231[6] = 1;
   out_6647761875740996231[7] = 0;
   out_6647761875740996231[8] = 0;
   out_6647761875740996231[9] = 0;
   out_6647761875740996231[10] = 0;
   out_6647761875740996231[11] = 0;
   out_6647761875740996231[12] = 0;
   out_6647761875740996231[13] = 0;
   out_6647761875740996231[14] = 0;
   out_6647761875740996231[15] = 0;
   out_6647761875740996231[16] = 0;
   out_6647761875740996231[17] = 0;
   out_6647761875740996231[18] = 0;
   out_6647761875740996231[19] = 0;
   out_6647761875740996231[20] = 0;
   out_6647761875740996231[21] = 0;
   out_6647761875740996231[22] = 0;
   out_6647761875740996231[23] = 0;
   out_6647761875740996231[24] = 0;
   out_6647761875740996231[25] = 1;
   out_6647761875740996231[26] = 0;
   out_6647761875740996231[27] = 0;
   out_6647761875740996231[28] = 0;
   out_6647761875740996231[29] = 0;
   out_6647761875740996231[30] = 0;
   out_6647761875740996231[31] = 0;
   out_6647761875740996231[32] = 0;
   out_6647761875740996231[33] = 0;
   out_6647761875740996231[34] = 0;
   out_6647761875740996231[35] = 0;
   out_6647761875740996231[36] = 0;
   out_6647761875740996231[37] = 0;
   out_6647761875740996231[38] = 0;
   out_6647761875740996231[39] = 0;
   out_6647761875740996231[40] = 0;
   out_6647761875740996231[41] = 0;
   out_6647761875740996231[42] = 0;
   out_6647761875740996231[43] = 0;
   out_6647761875740996231[44] = 1;
   out_6647761875740996231[45] = 0;
   out_6647761875740996231[46] = 0;
   out_6647761875740996231[47] = 0;
   out_6647761875740996231[48] = 0;
   out_6647761875740996231[49] = 0;
   out_6647761875740996231[50] = 0;
   out_6647761875740996231[51] = 0;
   out_6647761875740996231[52] = 0;
   out_6647761875740996231[53] = 0;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_4, H_4, NULL, in_z, in_R, in_ea, MAHA_THRESH_4);
}
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_10, H_10, NULL, in_z, in_R, in_ea, MAHA_THRESH_10);
}
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_13, H_13, NULL, in_z, in_R, in_ea, MAHA_THRESH_13);
}
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_14, H_14, NULL, in_z, in_R, in_ea, MAHA_THRESH_14);
}
void pose_err_fun(double *nom_x, double *delta_x, double *out_3794781474565944767) {
  err_fun(nom_x, delta_x, out_3794781474565944767);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_1785526752181265949) {
  inv_err_fun(nom_x, true_x, out_1785526752181265949);
}
void pose_H_mod_fun(double *state, double *out_364563542344153911) {
  H_mod_fun(state, out_364563542344153911);
}
void pose_f_fun(double *state, double dt, double *out_8524661368086289470) {
  f_fun(state,  dt, out_8524661368086289470);
}
void pose_F_fun(double *state, double dt, double *out_8641605173645304551) {
  F_fun(state,  dt, out_8641605173645304551);
}
void pose_h_4(double *state, double *unused, double *out_7802382592024468099) {
  h_4(state, unused, out_7802382592024468099);
}
void pose_H_4(double *state, double *unused, double *out_3564973443445623935) {
  H_4(state, unused, out_3564973443445623935);
}
void pose_h_10(double *state, double *unused, double *out_7977735798628373704) {
  h_10(state, unused, out_7977735798628373704);
}
void pose_H_10(double *state, double *unused, double *out_43825889513204844) {
  H_10(state, unused, out_43825889513204844);
}
void pose_h_13(double *state, double *unused, double *out_7781571764948341823) {
  h_13(state, unused, out_7781571764948341823);
}
void pose_H_13(double *state, double *unused, double *out_4045657764871076994) {
  H_13(state, unused, out_4045657764871076994);
}
void pose_h_14(double *state, double *unused, double *out_3902972318405678536) {
  h_14(state, unused, out_3902972318405678536);
}
void pose_H_14(double *state, double *unused, double *out_6647761875740996231) {
  H_14(state, unused, out_6647761875740996231);
}
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
}

const EKF pose = {
  .name = "pose",
  .kinds = { 4, 10, 13, 14 },
  .feature_kinds = {  },
  .f_fun = pose_f_fun,
  .F_fun = pose_F_fun,
  .err_fun = pose_err_fun,
  .inv_err_fun = pose_inv_err_fun,
  .H_mod_fun = pose_H_mod_fun,
  .predict = pose_predict,
  .hs = {
    { 4, pose_h_4 },
    { 10, pose_h_10 },
    { 13, pose_h_13 },
    { 14, pose_h_14 },
  },
  .Hs = {
    { 4, pose_H_4 },
    { 10, pose_H_10 },
    { 13, pose_H_13 },
    { 14, pose_H_14 },
  },
  .updates = {
    { 4, pose_update_4 },
    { 10, pose_update_10 },
    { 13, pose_update_13 },
    { 14, pose_update_14 },
  },
  .Hes = {
  },
  .sets = {
  },
  .extra_routines = {
  },
};

ekf_lib_init(pose)
